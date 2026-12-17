"""Seasonal portrait generation backend adapters (SEASONAL_PORTRAIT_PLAN.md
§2.6, U3).

Route policy (JR's Q-Base/Q-Comfy answers and the Q-Comfy amendment, JR M-5300):

* Per-pass defaults: **initial base headshot generation** (``kind="base"``) uses
  ``codex`` subscription image tool (``gpt-image-2.5-sunburst``) primary ->
  ``antigravity`` subscription fallback. Every **seasonal edit pass**
  (``jersey``, ``hair``, ``facial_hair``, ``jewelry``, ``age_up``) defaults to
  **local ComfyUI primary** -> ``antigravity`` subscription fallback only when
  local is unavailable/fails; edit passes never fall back to Sunburst quota and
  never use a paid API. Explicit non-codex ``route_order``/``backend`` (or config
  ``route_policy``) overrides are honored for backcompat; any edit pass naming
  codex is refused before any call (N-7/M-5319).
* ``codex``: the Codex subscription image-tool route, reserved for initial base
  headshot generation (``kind='base'``) only, driven through a configured
  external command wrapper. It never calls a remote API directly and never
  reads a paid API key; edit requests are refused.
* ``antigravity``: the offline Antigravity subscription route
  (``nano-banana-3``), driven through a configured external command/session
  wrapper. Seed may be recorded or ignored; the review gate is the acceptance
  bar.
* ``comfyui``: local ComfyUI REST edit workflow
  (``/upload/image`` → ``POST /prompt`` → ``GET /history/{id}`` → ``GET /view``)
  with a configured workflow template and node mapping. Disabled unless
  configured/enabled; local edit quality/identity preservation is unproven until
  the U6 PC/ComfyUI sample spike, so Antigravity stays the fallback.

No paid image route is ever called: paid/unsupported route names and any
config carrying an API-key/token field are refused before any generation. The
adapter module deliberately has no import of any paid client or legacy
generator module; external commands receive an environment with API-key/token
variables removed.

Public interface (plan §2.6)::

    PortraitRequest(kind, prompt, ref_images, size=(896, 1152), seed=None, config={})
    PortraitBackend (Protocol: name, available(config) -> bool, generate(request) -> bytes)
    SeasonBackendError(ValueError)
    BACKEND_REGISTRY = {"codex": CodexSubscriptionBackend,
                        "antigravity": AntigravityEditBackend,
                        "comfyui": ComfyUIEditBackend}
    PAID_OR_UNSUPPORTED_ROUTES = {"openai", "gemini", "gemini_api", "google", "paid"}
    DEFAULT_ROUTE_ORDER = ("comfyui", "antigravity")  # edit passes
    DEFAULT_BASE_ROUTE_ORDER = ("codex", "antigravity")  # initial base headshots
    DEFAULT_ROUTE_POLICY = {"base": ("codex","antigravity"),
                            "jersey": ("comfyui","antigravity"), ...}
    validate_backend_name(name, *, enabled=None) -> str
    generate_with_fallback(request, *, route_order=None, configs=None,
                           enabled=None, backend=None, route_policy=None)
        -> (image_bytes, provenance)

Command-wrapper protocol (``codex`` and ``antigravity``):

* A fresh per-call directory is created inside the configured ``out_dir`` /
  ``work_dir`` (``codex``) or ``out_dir`` (``antigravity``). Reference images
  are written there (or under ``ref_dir`` / ``ref_path`` for ``antigravity``),
  and ``prompt.txt`` plus ``request.json`` are written in the work directory.
* The configured ``command`` (a string split with ``shlex`` or an argv list) is
  run with ``shell=False``, cwd in the work dir (``codex``) or out dir
  (``antigravity``). The prompt is appended as ``[prompt_flag, prompt]``
  (default flag ``--prompt``; ``prompt_flag=False`` passes it bare;
  ``pass_prompt=False`` omits it). Optional ``extra_args`` are appended too.
* Useful environment variables are exported, including
  ``MU_PORTRAIT_PROMPT_PATH``, ``MU_PORTRAIT_PROMPT_FILE``,
  ``MU_PORTRAIT_WORK_DIR``, ``MU_PORTRAIT_OUT_DIR``, ``MU_PORTRAIT_REF_DIR``,
  ``MU_PORTRAIT_REF_PATHS``, ``MU_PORTRAIT_MODEL``, ``MU_PORTRAIT_KIND``,
  ``MU_PORTRAIT_SIZE``, ``MU_PORTRAIT_SEED`` (when a seed is given) and, for
  antigravity, ``MU_BROWSER_REF_PATH`` (first reference image) plus
  ``MU_PORTRAIT_OUTPUT_PATH`` when an exact ``output_path`` is configured.
* After the command exits 0, any PNG/image file whose path/signature is new
  versus the pre-command snapshot is collected; the newest one (by mtime_ns,
  then name) is used, or the configured exact ``output_path`` is used when it
  changed. Pre-existing images are never reused.
* ``codex`` validates the result as a PNG decodable by Pillow and returns an
  RGBA PNG (converting RGB/palette to RGBA); with ``resize_to_request: true``
  it resizes to ``request.size`` (default off — the exact image bytes are
  returned when already RGBA PNG of the requested size). ``antigravity``
  validates that the new file decodes as an image and returns its bytes.
* Output size/orientation/format metadata from the last call is kept on the
  backend instance as ``last_metadata``.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import os
import shlex
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable
from urllib import error as urlerror
from urllib import parse as urlparse
from urllib import request as urlrequest

from PIL import Image

from headshots.portraits.season_policy import (
    BASE_ROUTE_ORDER,
    DEFAULT_ROUTE_POLICY,
    EDIT_ROUTE_ORDER,
    normalize_route_policy,
    route_order_for,
)
from headshots.portraits.season_prompts import NEGATIVE_LIST, prompt_sha256

#: Subscription image models pinned by Q-Base/Q-Comfy.
CODEX_MODEL = "gpt-image-2.5-sunburst"
ANTIGRAVITY_MODEL = "nano-banana-3"
COMFYUI_DEFAULT_MODEL = "local-comfyui-edit"

#: Local ComfyUI default host (§2.6; COMFYUI_HOST overrides).
COMFYUI_DEFAULT_HOST = "http://localhost:8188"

#: Routes that may never be selected or configured.
PAID_OR_UNSUPPORTED_ROUTES: frozenset[str] = frozenset({
    "openai", "gemini", "gemini_api", "google", "paid",
})

#: Default fallback order for seasonal EDIT passes (Q-Comfy amendment): local
#: ComfyUI primary -> Antigravity subscription fallback, never Sunburst quota.
DEFAULT_ROUTE_ORDER: tuple[str, ...] = EDIT_ROUTE_ORDER
#: Default fallback order for initial BASE headshot generation only.
DEFAULT_BASE_ROUTE_ORDER: tuple[str, ...] = BASE_ROUTE_ORDER

#: Config keys that name credentials or paid API access; any config with one
#: of these is refused before a backend is constructed or called.
_PAID_KEY_EXACT = frozenset({
    "api_key", "apikey", "openai_api_key", "gemini_api_key", "google_api_key",
    "token", "access_token", "refresh_token",
    "bearer_token", "auth_token", "authorization", "secret", "api_secret",
    "client_secret", "password", "credentials",
})
_PAID_ROUTE_KEY_NAMES = frozenset({"route", "backend", "provider", "service"})
_MODEL_KEY_NAMES = frozenset({"model", "image_model", "model_name"})
#: Model-name fragments that indicate a paid/unsupported image route.
_PAID_MODEL_FRAGMENTS = tuple(sorted(PAID_OR_UNSUPPORTED_ROUTES)) + (
    "nano-banana-2", "gemini-nano-banana-2.1", "gemini-nano-banana",
)
_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")


class SeasonBackendError(ValueError):
    """A seasonal backend refused, failed, timed out, or returned an invalid image."""

    def __init__(self, message: str, *, attempts: Sequence[Mapping[str, Any]] | None = None):
        super().__init__(message)
        self.attempts = [dict(a) for a in attempts] if attempts is not None else None


@dataclass(frozen=True)
class PortraitRequest:
    """One seasonal portrait pass request handed to a backend (plan §2.6)."""

    kind: str
    prompt: str
    ref_images: list[bytes] = field(default_factory=list)
    size: tuple[int, int] = (896, 1152)
    seed: int | None = None
    config: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.kind, str) or not self.kind.strip():
            raise ValueError("PortraitRequest.kind must be a non-empty string")
        if not isinstance(self.prompt, str) or not self.prompt.strip():
            raise ValueError("PortraitRequest.prompt must be a non-empty string")
        refs = self.ref_images
        if refs is None:
            refs = []
        if not isinstance(refs, (list, tuple)):
            raise ValueError("PortraitRequest.ref_images must be a list of bytes")
        for index, ref in enumerate(refs):
            if not isinstance(ref, (bytes, bytearray)):
                raise ValueError(f"PortraitRequest.ref_images[{index}] must be bytes")
        object.__setattr__(self, "ref_images", [bytes(r) for r in refs])
        if (not isinstance(self.size, (list, tuple)) or len(self.size) != 2
                or any(isinstance(v, bool) or not isinstance(v, int) or v <= 0 for v in self.size)):
            raise ValueError("PortraitRequest.size must be a pair of positive integers")
        object.__setattr__(self, "size", (int(self.size[0]), int(self.size[1])))
        if self.seed is not None and (isinstance(self.seed, bool) or not isinstance(self.seed, int)):
            raise ValueError("PortraitRequest.seed must be an integer or None")
        config = self.config
        if config is None:
            config = {}
        if not isinstance(config, Mapping):
            raise ValueError("PortraitRequest.config must be a mapping")
        object.__setattr__(self, "config", dict(config))


@runtime_checkable
class PortraitBackend(Protocol):
    """Backend protocol (plan §2.6)."""

    name: str

    def available(self, config) -> bool: ...

    def generate(self, request: PortraitRequest) -> bytes: ...


# --- config validation ----------------------------------------------------------------------------
def _normalize_key(key: Any) -> str:
    return str(key).strip().lower().replace("-", "_")


def _is_paid_key(key: Any) -> bool:
    name = _normalize_key(key)
    if name in _PAID_KEY_EXACT:
        return True
    if name in PAID_OR_UNSUPPORTED_ROUTES:
        return True
    if "api_key" in name or "apikey" in name or name.endswith("_key"):
        return True
    if name == "token" or name.endswith("_token"):
        return True
    if "secret" in name or "password" in name:
        return True
    return False


def _is_paid_model(value: Any) -> bool:
    text = str(value or "").strip().lower()
    if not text:
        return False
    return any(fragment in text for fragment in _PAID_MODEL_FRAGMENTS)


def _validate_config_mapping(config: Any, *, where: str) -> dict[str, Any]:
    """Refuse paid routes/keys/models anywhere in a config mapping."""
    if config is None:
        return {}
    if not isinstance(config, Mapping):
        raise SeasonBackendError(f"{where}: backend config must be a mapping")

    def walk(value: Any, path: str) -> None:
        if isinstance(value, Mapping):
            for key, item in value.items():
                key_text = str(key)
                child_path = f"{path}.{key_text}" if path else key_text
                if _is_paid_key(key_text):
                    raise SeasonBackendError(
                        f"{where}: refused config field {child_path!r} "
                        "(paid API key/token/route fields are not allowed)"
                    )
                normalized = _normalize_key(key_text)
                if normalized in _PAID_ROUTE_KEY_NAMES and isinstance(item, str):
                    if item.strip().lower() in PAID_OR_UNSUPPORTED_ROUTES:
                        raise SeasonBackendError(
                            f"{where}: refused paid/unsupported route {item!r} in {child_path!r}"
                        )
                if normalized in _MODEL_KEY_NAMES and item is not None:
                    if _is_paid_model(item):
                        raise SeasonBackendError(
                            f"{where}: refused paid/unsupported model {item!r} in {child_path!r}"
                        )
                walk(item, child_path)
        elif isinstance(value, (list, tuple)):
            for index, item in enumerate(value):
                walk(item, f"{path}[{index}]")

    walk(config, "")
    return copy.deepcopy(dict(config))


def validate_backend_config(backend_name: str, config: Any = None) -> dict[str, Any]:
    """Validate one backend config and return a plain dict copy."""
    name = str(backend_name or "").strip().lower()
    return _validate_config_mapping(config, where=f"backend {name or '?'}")


def _route_enabled(route: str, enabled: Any) -> bool:
    if enabled is None:
        return True
    if isinstance(enabled, bool):
        return enabled
    if isinstance(enabled, Mapping):
        if route in enabled:
            return bool(enabled[route])
        return True
    if isinstance(enabled, str):
        return enabled.strip().lower() == route
    if isinstance(enabled, (list, tuple, set, frozenset)):
        return route in {str(item).strip().lower() for item in enabled}
    raise SeasonBackendError(f"enabled: unsupported gating value {enabled!r}")


def validate_backend_name(name: Any, *, enabled: Any = None) -> str:
    """Normalize and validate a backend route name before any call.

    Paid/unsupported routes (``PAID_OR_UNSUPPORTED_ROUTES``) and unknown names
    raise ``SeasonBackendError``; an explicitly disabled route also raises.
    """
    if not isinstance(name, str) or not name.strip():
        raise SeasonBackendError("validate_backend_name: backend name must be a non-empty string")
    key = name.strip().lower()
    if key in PAID_OR_UNSUPPORTED_ROUTES:
        raise SeasonBackendError(
            f"validate_backend_name: paid/unsupported route {name!r} is refused; "
            f"allowed routes are {sorted(BACKEND_REGISTRY)}"
        )
    if key not in BACKEND_REGISTRY:
        raise SeasonBackendError(
            f"validate_backend_name: unknown backend {name!r}; "
            f"allowed routes are {sorted(BACKEND_REGISTRY)}"
        )
    if enabled is not None and not _route_enabled(key, enabled):
        raise SeasonBackendError(f"validate_backend_name: backend {key!r} is disabled")
    return key


# --- environment / image helpers ------------------------------------------------------------------
def _is_paid_env_name(name: str) -> bool:
    upper = str(name).upper()
    if upper.endswith("_API_KEY") or upper.endswith("_APIKEY") or upper.endswith("_TOKEN"):
        return True
    if "API_KEY" in upper or "ACCESS_TOKEN" in upper or "REFRESH_TOKEN" in upper:
        return True
    if upper in {"GOOGLE_APPLICATION_CREDENTIALS", "AUTHORIZATION", "BEARER_TOKEN"}:
        return True
    return False


def _clean_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """Copy the environment while skipping credential/API-key variables.

    Keys are skipped before their values are read, so paid key variables are
    never accessed or forwarded to a configured external command.
    """
    env: dict[str, str] = {}
    for key in os.environ:
        if _is_paid_env_name(key):
            continue
        try:
            env[key] = os.environ[key]
        except Exception:
            continue
    if extra:
        for key, value in extra.items():
            if _is_paid_env_name(key):
                continue
            env[str(key)] = str(value)
    return env


def _open_image(data: bytes) -> tuple[Image.Image, str, int]:
    try:
        image = Image.open(io.BytesIO(data))
        fmt = (image.format or "").upper()
        image.load()
        orientation = 1
        try:
            orientation = int(image.getexif().get(274, 1) or 1)
        except Exception:
            orientation = 1
        return image, fmt, orientation
    except Exception as exc:
        raise SeasonBackendError(f"invalid image bytes: {exc}") from None


def _validate_image_generic(data: Any) -> dict[str, Any]:
    if not isinstance(data, (bytes, bytearray)) or not bytes(data):
        raise SeasonBackendError("backend returned empty or non-bytes image data")
    image, fmt, orientation = _open_image(bytes(data))
    return {
        "width": image.width,
        "height": image.height,
        "mode": image.mode,
        "format": fmt,
        "orientation": orientation,
    }


def _codex_output_image(data: bytes, request: PortraitRequest, config: Mapping[str, Any],
                        source: str) -> tuple[bytes, dict[str, Any]]:
    """Validate Codex output as PNG and return an RGBA PNG, optionally resized."""
    if not isinstance(data, (bytes, bytearray)) or not bytes(data):
        raise SeasonBackendError("codex backend produced empty image data")
    raw = bytes(data)
    image, fmt, orientation = _open_image(raw)
    if fmt != "PNG":
        raise SeasonBackendError(f"codex backend output {source} is not a PNG (got {fmt or '?'})")
    original = (image.width, image.height, image.mode)
    converted = False
    resized = False
    if image.mode != "RGBA":
        image = image.convert("RGBA")
        converted = True
    resize_flag = bool(config.get("resize_to_request", config.get("resize", False)))
    if resize_flag and (image.width, image.height) != tuple(request.size):
        image = image.resize(tuple(request.size), Image.Resampling.LANCZOS)
        resized = True
    if converted or resized:
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        out = buf.getvalue()
    else:
        out = raw
    return out, {
        "width": image.width,
        "height": image.height,
        "mode": image.mode,
        "format": "PNG",
        "orientation": orientation,
        "original_width": original[0],
        "original_height": original[1],
        "original_mode": original[2],
        "converted_to_rgba": converted,
        "resized": resized,
        "source": source,
    }


# --- provenance helpers ---------------------------------------------------------------------------
def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def config_sha256(config: Any = None) -> str:
    """SHA-256 of canonical JSON of a backend config (empty mapping when None)."""
    payload = {} if config is None else config
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


#: Alias kept for callers that read ``config_sha256`` from provenance helpers.
config_digest = config_sha256


def ref_image_sha256(ref_images: Sequence[bytes] | None) -> str | None:
    """SHA-256 over ordered reference images (single image -> its own digest)."""
    if not ref_images:
        return None
    refs = list(ref_images)
    if len(refs) == 1:
        return hashlib.sha256(bytes(refs[0])).hexdigest()
    digest = hashlib.sha256()
    for index, data in enumerate(refs):
        per = hashlib.sha256(bytes(data)).hexdigest()
        digest.update(f"{index}:{per}\n".encode("utf-8"))
    return digest.hexdigest()


#: Alias matching the provenance field name.
ref_images_sha256 = ref_image_sha256


def build_provenance(*, route: str, backend: str | None = None, model: str | None = None,
                     prompt: str = "", seed: int | None = None, config: Any = None,
                     attempts: Sequence[Mapping[str, Any]] | None = None,
                     ref_images: Sequence[bytes] | None = None,
                     size: tuple[int, int] = (896, 1152)) -> dict[str, Any]:
    """Build the provenance dict recorded by ``generate_with_fallback``."""
    return {
        "route": str(route),
        "backend": str(backend if backend is not None else route),
        "model": model,
        "prompt_sha256": prompt_sha256(prompt),
        "seed": seed,
        "config_sha256": config_sha256(config),
        "attempts": [dict(a) for a in (attempts or [])],
        "ref_image_sha256": ref_image_sha256(ref_images),
        "size": [int(size[0]), int(size[1])],
    }


# --- shared command backend helpers ---------------------------------------------------------------
def _split_command(command: Any, *, backend: str) -> list[str]:
    if isinstance(command, (list, tuple)):
        argv = [str(part) for part in command]
    elif isinstance(command, str):
        argv = shlex.split(command)
    else:
        raise SeasonBackendError(f"{backend} backend: command must be a string or argv list")
    if not argv:
        raise SeasonBackendError(f"{backend} backend: command is empty")
    return argv


def _snapshot_images(roots: Sequence[Path]) -> dict[Path, tuple[int, int]]:
    files: dict[Path, tuple[int, int]] = {}
    seen: set[Path] = set()
    for root in roots:
        if root is None or root in seen:
            continue
        seen.add(root)
        if not root.exists():
            continue
        try:
            if root.is_file():
                candidates = [root]
            else:
                candidates = [p for p in root.rglob("*") if p.is_file()]
        except OSError:
            continue
        for path in candidates:
            try:
                if path.suffix.lower() not in _IMAGE_SUFFIXES:
                    continue
                stat = path.stat()
                files[path] = (stat.st_mtime_ns, stat.st_size)
            except OSError:
                continue
    return files


def _new_images(roots: Sequence[Path], before: Mapping[Path, tuple[int, int]]) -> list[Path]:
    found: list[Path] = []
    seen: set[Path] = set()
    for root in roots:
        if root is None or root in seen:
            continue
        seen.add(root)
        if not root.exists():
            continue
        try:
            candidates = [root] if root.is_file() else [p for p in root.rglob("*") if p.is_file()]
        except OSError:
            continue
        for path in candidates:
            try:
                if path.suffix.lower() not in _IMAGE_SUFFIXES:
                    continue
                stat = path.stat()
                signature = (stat.st_mtime_ns, stat.st_size)
                if signature[1] <= 0:
                    continue
                if before.get(path) != signature:
                    found.append(path)
            except OSError:
                continue
    return found


def _wait_newest_image(roots: Sequence[Path], before: Mapping[Path, tuple[int, int]],
                       *, deadline: float, poll: float, exact_path: Path | None = None,
                       before_exact: tuple[int, int] | None = None) -> Path | None:
    while True:
        candidates = _new_images(roots, before)
        if exact_path is not None and exact_path.exists() and exact_path.is_file():
            try:
                stat = exact_path.stat()
                signature = (stat.st_mtime_ns, stat.st_size)
                if signature[1] > 0 and before_exact != signature:
                    candidates.append(exact_path)
            except OSError:
                pass
        if candidates:
            return max(candidates, key=lambda p: (p.stat().st_mtime_ns, str(p)))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        time.sleep(min(max(0.01, poll), remaining))


def _run_command(argv: list[str], *, env: Mapping[str, str], cwd: Path, timeout_s: float,
                 backend: str) -> subprocess.CompletedProcess:
    started = time.monotonic()
    try:
        completed = subprocess.run(
            argv,
            shell=False,
            capture_output=True,
            text=True,
            timeout=max(0.01, timeout_s),
            env=dict(env),
            cwd=str(cwd),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise SeasonBackendError(
            f"{backend} backend command {argv!r} timed out after {timeout_s:g}s"
        ) from exc
    except OSError as exc:
        raise SeasonBackendError(
            f"{backend} backend could not run command {argv!r}: {exc}"
        ) from exc
    if completed.returncode != 0:
        stderr_lines = (completed.stderr or "").strip().splitlines()
        tail = " | ".join(stderr_lines[-5:]) or "(no stderr)"
        raise SeasonBackendError(
            f"{backend} backend command {argv!r} exited with status "
            f"{completed.returncode}: {tail}"
        )
    if time.monotonic() - started < 0:
        raise SeasonBackendError(f"{backend} backend command clock error")
    return completed


def _command_argv(config: Mapping[str, Any], request: PortraitRequest, *, backend: str) -> list[str]:
    argv = _split_command(config.get("command"), backend=backend)
    extra_args = config.get("extra_args", config.get("args"))
    if extra_args:
        if isinstance(extra_args, str):
            argv.extend(shlex.split(extra_args))
        elif isinstance(extra_args, (list, tuple)):
            argv.extend(str(part) for part in extra_args)
        else:
            raise SeasonBackendError(f"{backend} backend: extra_args must be a string or list")
    if config.get("pass_prompt", True) is not False:
        prompt_flag = config.get("prompt_flag", "--prompt")
        if prompt_flag is not None and prompt_flag is not False and str(prompt_flag).strip():
            argv.extend([str(prompt_flag), request.prompt])
        else:
            argv.append(request.prompt)
    return argv


def _write_ref_files(directory: Path, ref_images: Sequence[bytes], *,
                     ref_path: Path | None = None) -> list[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for index, data in enumerate(ref_images):
        if index == 0 and ref_path is not None:
            ref_path.parent.mkdir(parents=True, exist_ok=True)
            ref_path.write_bytes(bytes(data))
            paths.append(ref_path)
        else:
            if index == 1 and ref_path is not None:
                path = ref_path.with_name(f"{ref_path.stem}_01{ref_path.suffix or '.png'}")
            else:
                path = directory / f"ref_{index:02d}.png"
            path.write_bytes(bytes(data))
            paths.append(path)
    return paths


class _CommandBackendBase:
    """Shared config handling for the two subscription command adapters."""

    name = ""
    DEFAULT_MODEL = ""
    DEFAULT_TIMEOUT = 900.0
    DEFAULT_POLL = 0.5

    def __init__(self, config: Mapping[str, Any] | None = None) -> None:
        validated = validate_backend_config(self.name, config or {})
        self.default_config: dict[str, Any] = validated
        self.last_metadata: dict[str, Any] | None = None

    def _merged_config(self, config: Any = None) -> dict[str, Any]:
        override = validate_backend_config(self.name, config or {})
        merged = copy.deepcopy(self.default_config)
        merged.update(override)
        # Validate again in case a nested paid field was introduced by merge.
        return validate_backend_config(self.name, merged)

    def model_for(self, config: Any = None) -> str:
        merged = self._merged_config(config)
        model = merged.get("model")
        if model is not None and str(model).strip():
            return str(model).strip()
        return self.DEFAULT_MODEL

    def _base_available(self, config: Any = None) -> bool:
        merged = self._merged_config(config)
        if not merged.get("command"):
            return False
        return bool(self._out_dir_value(merged))

    @staticmethod
    def _out_dir_value(config: Mapping[str, Any]) -> Any:
        return config.get("out_dir") or config.get("work_dir")


class CodexSubscriptionBackend(_CommandBackendBase):
    """Primary route: configured Codex subscription image-tool command wrapper.

    Model pinned by default to ``gpt-image-2.5-sunburst``. Requires ``command``
    and ``out_dir`` (or ``work_dir``); missing either makes ``available`` False
    and ``generate`` raise ``SeasonBackendError``. The command runs with
    ``shell=False`` in a fresh per-call work directory under the out dir.
    """

    name = "codex"
    DEFAULT_MODEL = CODEX_MODEL

    def available(self, config: Any = None) -> bool:
        return self._base_available(config)

    def generate(self, request: PortraitRequest) -> bytes:
        if not isinstance(request, PortraitRequest):
            raise SeasonBackendError("CodexSubscriptionBackend.generate needs a PortraitRequest")
        if str(request.kind or "").strip().lower() != "base":
            raise SeasonBackendError(
                f"codex backend is reserved for initial base headshot generation (kind='base'), "
                f"not edit pass kind {request.kind!r}")
        config = self._merged_config(request.config)
        command = config.get("command")
        base_value = self._out_dir_value(config)
        if not command or not base_value:
            raise SeasonBackendError(
                "codex backend requires 'command' and 'out_dir' (or 'work_dir') config entries"
            )
        base_dir = Path(base_value)
        base_dir.mkdir(parents=True, exist_ok=True)
        work_dir = Path(tempfile.mkdtemp(prefix="mu-codex-portrait-", dir=str(base_dir)))
        model = self.model_for(config)
        timeout_s = float(config.get("timeout", self.DEFAULT_TIMEOUT))
        poll_s = float(config.get("poll", config.get("poll_interval", self.DEFAULT_POLL)))

        ref_paths = _write_ref_files(work_dir, request.ref_images)
        prompt_path = work_dir / "prompt.txt"
        prompt_path.write_text(request.prompt + "\n", encoding="utf-8")
        (work_dir / "request.json").write_text(
            json.dumps({
                "kind": request.kind,
                "model": model,
                "seed": request.seed,
                "size": list(request.size),
                "prompt_sha256": prompt_sha256(request.prompt),
                "ref_images": [str(p) for p in ref_paths],
            }, indent=2),
            encoding="utf-8",
        )

        output_value = config.get("output_path", config.get("output_file", config.get("output")))
        exact_output: Path | None = None
        if output_value:
            exact_output = Path(str(output_value))
            if not exact_output.is_absolute():
                exact_output = work_dir / exact_output
        before_exact = None
        if exact_output is not None and exact_output.exists():
            try:
                stat = exact_output.stat()
                before_exact = (stat.st_mtime_ns, stat.st_size)
            except OSError:
                before_exact = None

        # Snapshot after writing prompt/refs so only command outputs count as new.
        scan_roots = [work_dir, base_dir]
        if exact_output is not None and exact_output.parent not in scan_roots:
            scan_roots.append(exact_output.parent)
        before = _snapshot_images(scan_roots)

        argv = _command_argv(config, request, backend="codex")
        env_extra: dict[str, str] = {
            "MU_PORTRAIT_BACKEND": "codex",
            "MU_PORTRAIT_MODEL": model,
            "MU_PORTRAIT_PROMPT_PATH": str(prompt_path),
            "MU_PORTRAIT_PROMPT_FILE": str(prompt_path),
            "MU_PORTRAIT_WORK_DIR": str(work_dir),
            "MU_PORTRAIT_OUT_DIR": str(work_dir),
            "MU_PORTRAIT_REF_DIR": str(work_dir),
            "MU_PORTRAIT_KIND": request.kind,
            "MU_PORTRAIT_SIZE": f"{request.size[0]}x{request.size[1]}",
            "MU_PORTRAIT_REF_PATHS": os.pathsep.join(str(p) for p in ref_paths),
            "MU_PORTRAIT_REFS": json.dumps([str(p) for p in ref_paths]),
        }
        if request.seed is not None:
            env_extra["MU_PORTRAIT_SEED"] = str(request.seed)
        for index, path in enumerate(ref_paths):
            env_extra[f"MU_PORTRAIT_REF_{index}"] = str(path)
        if ref_paths:
            env_extra["MU_PORTRAIT_REF_PATH"] = str(ref_paths[0])
            env_extra["MU_BROWSER_REF_PATH"] = str(ref_paths[0])
        if exact_output is not None:
            env_extra["MU_PORTRAIT_OUTPUT_PATH"] = str(exact_output)
            exact_output.parent.mkdir(parents=True, exist_ok=True)
        env = _clean_env(env_extra)

        deadline = time.monotonic() + timeout_s
        _run_command(argv, env=env, cwd=work_dir, timeout_s=timeout_s, backend="codex")
        new_file = _wait_newest_image(
            scan_roots, before, deadline=deadline, poll=poll_s,
            exact_path=exact_output, before_exact=before_exact,
        )
        if new_file is None:
            raise SeasonBackendError(
                f"codex backend command wrote no new PNG/image to {work_dir} within {timeout_s:g}s"
            )
        try:
            raw = new_file.read_bytes()
        except OSError as exc:
            raise SeasonBackendError(f"codex backend could not read output {new_file}: {exc}") from None
        out, metadata = _codex_output_image(raw, request, config, str(new_file))
        self.last_metadata = metadata
        return out


class AntigravityEditBackend(_CommandBackendBase):
    """Fallback route: configured Antigravity subscription edit command wrapper.

    Model pinned by default to ``nano-banana-3``. Writes reference images to
    ``ref_dir``/``ref_path`` (or the per-call work dir), runs the command with
    ``shell=False``, snapshots pre-existing images so old files are never reused,
    picks the newest new image after the command, validates it decodes, and
    returns its bytes. Seed is exported/recorded only, the subscription session
    is non-deterministic and review is the acceptance bar.
    """

    name = "antigravity"
    DEFAULT_MODEL = ANTIGRAVITY_MODEL

    def available(self, config: Any = None) -> bool:
        return self._base_available(config)

    def generate(self, request: PortraitRequest) -> bytes:
        if not isinstance(request, PortraitRequest):
            raise SeasonBackendError("AntigravityEditBackend.generate needs a PortraitRequest")
        config = self._merged_config(request.config)
        command = config.get("command")
        out_dir_value = self._out_dir_value(config)
        if not command or not out_dir_value:
            raise SeasonBackendError(
                "antigravity backend requires 'command' and 'out_dir' (or 'work_dir') config entries"
            )
        out_dir = Path(out_dir_value)
        out_dir.mkdir(parents=True, exist_ok=True)
        work_dir = Path(tempfile.mkdtemp(prefix="mu-antigravity-portrait-", dir=str(out_dir)))
        model = self.model_for(config)
        timeout_s = float(config.get("timeout", self.DEFAULT_TIMEOUT))
        poll_s = float(config.get("poll", config.get("poll_interval", self.DEFAULT_POLL)))

        ref_path_value = config.get("ref_path")
        ref_path = Path(str(ref_path_value)) if ref_path_value else None
        if ref_path is not None and not ref_path.is_absolute():
            ref_path = out_dir / ref_path
        ref_dir_value = config.get("ref_dir")
        if ref_dir_value:
            ref_dir = Path(str(ref_dir_value))
        else:
            ref_dir = work_dir
        ref_paths = _write_ref_files(ref_dir, request.ref_images, ref_path=ref_path)
        prompt_path = work_dir / "prompt.txt"
        prompt_path.write_text(request.prompt + "\n", encoding="utf-8")
        (work_dir / "request.json").write_text(
            json.dumps({
                "kind": request.kind,
                "model": model,
                "seed": request.seed,
                "size": list(request.size),
                "prompt_sha256": prompt_sha256(request.prompt),
                "ref_images": [str(p) for p in ref_paths],
            }, indent=2),
            encoding="utf-8",
        )

        output_value = config.get("output_path", config.get("output_file", config.get("output")))
        exact_output: Path | None = None
        if output_value:
            exact_output = Path(str(output_value))
            if not exact_output.is_absolute():
                exact_output = out_dir / exact_output
        before_exact = None
        if exact_output is not None and exact_output.exists():
            try:
                stat = exact_output.stat()
                before_exact = (stat.st_mtime_ns, stat.st_size)
            except OSError:
                before_exact = None

        # Snapshot after writing refs/prompt so only command outputs are new.
        scan_roots = [out_dir]
        if ref_path is not None and ref_path.parent not in scan_roots:
            scan_roots.append(ref_path.parent)
        if exact_output is not None and exact_output.parent not in scan_roots:
            scan_roots.append(exact_output.parent)
        before = _snapshot_images(scan_roots)

        argv = _command_argv(config, request, backend="antigravity")
        prompt_file_flag = config.get("prompt_file_flag")
        if prompt_file_flag:
            argv.extend([str(prompt_file_flag), str(prompt_path)])

        env_extra: dict[str, str] = {
            "MU_PORTRAIT_BACKEND": "antigravity",
            "MU_PORTRAIT_MODEL": model,
            "MU_ANTIGRAVITY_MODEL": model,
            "MU_AGY_MODEL": model,
            "MU_PORTRAIT_PROMPT_PATH": str(prompt_path),
            "MU_PORTRAIT_PROMPT_FILE": str(prompt_path),
            "MU_PORTRAIT_WORK_DIR": str(work_dir),
            "MU_PORTRAIT_OUT_DIR": str(out_dir),
            "MU_PORTRAIT_REF_DIR": str(ref_dir),
            "MU_PORTRAIT_KIND": request.kind,
            "MU_PORTRAIT_SIZE": f"{request.size[0]}x{request.size[1]}",
            "MU_PORTRAIT_REF_PATHS": os.pathsep.join(str(p) for p in ref_paths),
            "MU_PORTRAIT_REFS": json.dumps([str(p) for p in ref_paths]),
        }
        if ref_paths:
            env_extra["MU_BROWSER_REF_PATH"] = str(ref_paths[0])
            env_extra["MU_PORTRAIT_REF_PATH"] = str(ref_paths[0])
        for index, path in enumerate(ref_paths):
            env_extra[f"MU_PORTRAIT_REF_{index}"] = str(path)
        if request.seed is not None:
            env_extra["MU_PORTRAIT_SEED"] = str(request.seed)
        if config.get("profile"):
            env_extra["MU_BROWSER_PROFILE"] = str(config["profile"])
        if config.get("label"):
            env_extra["MU_AGY_LABEL"] = str(config["label"])
        if config.get("account"):
            env_extra["MU_AGY_ACCOUNT"] = str(config["account"])
        if exact_output is not None:
            env_extra["MU_PORTRAIT_OUTPUT_PATH"] = str(exact_output)
            exact_output.parent.mkdir(parents=True, exist_ok=True)
        env = _clean_env(env_extra)

        deadline = time.monotonic() + timeout_s
        _run_command(argv, env=env, cwd=out_dir, timeout_s=timeout_s, backend="antigravity")
        new_file = _wait_newest_image(
            scan_roots, before, deadline=deadline, poll=poll_s,
            exact_path=exact_output, before_exact=before_exact,
        )
        if new_file is None:
            raise SeasonBackendError(
                f"antigravity backend command wrote no new image to {out_dir} within {timeout_s:g}s"
            )
        try:
            raw = new_file.read_bytes()
        except OSError as exc:
            raise SeasonBackendError(
                f"antigravity backend could not read output {new_file}: {exc}"
            ) from None
        metadata = _validate_image_generic(raw)
        metadata["source"] = str(new_file)
        self.last_metadata = metadata
        return raw


# --- ComfyUI optional-later local edit adapter -----------------------------------------------------
def _node_id_from_ref(ref: Any) -> str | None:
    if ref is None:
        return None
    if isinstance(ref, Mapping):
        node = ref.get("node", ref.get("node_id", ref.get("id")))
        return str(node) if node is not None else None
    if isinstance(ref, (list, tuple)):
        return _node_id_from_ref(ref[0]) if ref else None
    return str(ref)


def _node_specs(ref: Any, default_field: str) -> list[dict[str, str]]:
    if ref is None:
        return []
    if isinstance(ref, Mapping):
        items = [ref]
    elif isinstance(ref, (list, tuple)):
        items = list(ref)
    else:
        items = [ref]
    specs: list[dict[str, str]] = []
    for item in items:
        if isinstance(item, Mapping):
            node = item.get("node", item.get("node_id", item.get("id")))
            node_field = item.get("input", item.get("field", default_field))
            if node is None:
                continue
            specs.append({"node": str(node), "input": str(node_field)})
        else:
            specs.append({"node": str(item), "input": default_field})
    return specs


def _substitute_placeholders(value: Any, tokens: Mapping[str, Any]) -> Any:
    if isinstance(value, Mapping):
        return {key: _substitute_placeholders(item, tokens) for key, item in value.items()}
    if isinstance(value, list):
        return [_substitute_placeholders(item, tokens) for item in value]
    if isinstance(value, tuple):
        return [_substitute_placeholders(item, tokens) for item in value]
    if isinstance(value, str):
        text = value
        for key, replacement in tokens.items():
            variants = (
                "{{" + key + "}}",
                "{{" + key.upper() + "}}",
                "{" + key + "}",
                "{" + key.upper() + "}",
            )
            for token in variants:
                if text == token:
                    return replacement
                if token in text:
                    text = text.replace(token, str(replacement))
        return text
    return value


def _load_comfy_workflow(config: Mapping[str, Any]) -> dict[str, Any]:
    workflow = config.get("workflow")
    if workflow is None:
        workflow = config.get("workflow_path")
    if workflow is None:
        raise SeasonBackendError("ComfyUIEditBackend requires a 'workflow' config entry")
    if isinstance(workflow, Mapping):
        data: Any = copy.deepcopy(dict(workflow))
    elif isinstance(workflow, str):
        text = workflow.strip()
        if not text:
            raise SeasonBackendError("ComfyUIEditBackend workflow is empty")
        if text.startswith("{"):
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                raise SeasonBackendError(f"ComfyUIEditBackend workflow JSON is invalid: {exc}") from None
        else:
            path = Path(text)
            if not path.is_file():
                raise SeasonBackendError(f"ComfyUIEditBackend workflow file not found: {text}")
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise SeasonBackendError(
                    f"ComfyUIEditBackend could not read workflow {text}: {exc}"
                ) from None
    else:
        raise SeasonBackendError("ComfyUIEditBackend workflow must be a JSON mapping or path")
    if not isinstance(data, dict) or not data:
        raise SeasonBackendError("ComfyUIEditBackend workflow must be a non-empty JSON object")
    return data


class ComfyUIEditBackend:
    """Optional-later local ComfyUI instruction/identity edit workflow adapter.

    Config entries:

    * ``host`` — ComfyUI base URL (default ``COMFYUI_HOST`` env or
      ``http://localhost:8188``).
    * ``workflow`` / ``workflow_path`` — workflow JSON mapping or path to a JSON
      file; string values may use placeholders ``{{prompt}}``,
      ``{{negative_prompt}}``, ``{{seed}}``, ``{{image}}``, ``{{mask}}``,
      ``{{width}}``, ``{{height}}``, ``{{kind}}`` (upper-case single-brace
      variants are also accepted).
    * ``node_map`` — mapping of role to node id or ``{"node": id, "input": field}``
      (or list of those for multiple reference images): ``prompt``/``positive``
      (default field ``text``), ``negative`` (``text``), ``input_image``/
      ``input_images`` (``image``), ``mask`` (``image``), ``seed`` (``seed``),
      ``output`` (output node id used when reading history).
    * ``timeout`` (default 120 s), ``poll``/``poll_interval`` (default 0.5 s),
      ``negative_prompt`` (optional), ``enabled`` (default: True only when a
      workflow is configured), optional ``model`` label for provenance.

    It talks to ComfyUI's REST API with ``/upload/image`` (when reference images
    are given), ``POST /prompt``, polling ``GET /history/{prompt_id}`` and
    ``GET /view``. Response bytes must decode as an image. Timeouts, connection
    errors, invalid images and missing config raise ``SeasonBackendError`` so the
    fallback chain proceeds. The adapter writes no local files.
    """

    name = "comfyui"
    DEFAULT_MODEL = COMFYUI_DEFAULT_MODEL
    DEFAULT_TIMEOUT = 120.0
    DEFAULT_POLL = 0.5

    def __init__(self, config: Mapping[str, Any] | None = None) -> None:
        self.default_config = validate_backend_config(self.name, config or {})
        self.last_metadata: dict[str, Any] | None = None

    def _merged_config(self, config: Any = None) -> dict[str, Any]:
        override = validate_backend_config(self.name, config or {})
        merged = copy.deepcopy(self.default_config)
        merged.update(override)
        return validate_backend_config(self.name, merged)

    def model_for(self, config: Any = None) -> str:
        merged = self._merged_config(config)
        model = merged.get("model")
        if model is not None and str(model).strip():
            return str(model).strip()
        return self.DEFAULT_MODEL

    def _host(self, config: Mapping[str, Any]) -> str:
        host = config.get("host") or os.environ.get("COMFYUI_HOST") or COMFYUI_DEFAULT_HOST
        return str(host).strip().rstrip("/")

    def _is_configured_enabled(self, config: Mapping[str, Any]) -> bool:
        if "enabled" in config and config["enabled"] is not None:
            return bool(config["enabled"])
        return bool(config.get("workflow") or config.get("workflow_path"))

    def available(self, config: Any = None) -> bool:
        merged = self._merged_config(config)
        if not self._is_configured_enabled(merged):
            return False
        if not self._host(merged):
            return False
        if not (merged.get("workflow") or merged.get("workflow_path")):
            return False
        try:
            _load_comfy_workflow(merged)
        except SeasonBackendError:
            return False
        return True

    def _apply_workflow(self, workflow: dict[str, Any], config: Mapping[str, Any],
                        request: PortraitRequest, uploaded: list[str], mask_name: str | None,
                        seed: int) -> dict[str, Any]:
        node_map = config.get("node_map") or {}
        if not isinstance(node_map, Mapping):
            raise SeasonBackendError("ComfyUIEditBackend node_map must be a mapping")
        negative_prompt = config.get("negative_prompt")
        if negative_prompt is None:
            negative_prompt = (
                "blurry, distorted, watermark, logo, brand name, low quality, "
                "changed face, changed skin tone, extra jewelry, changed background"
            )
        width, height = request.size
        tokens: dict[str, Any] = {
            "prompt": request.prompt,
            "positive": request.prompt,
            "negative_prompt": str(negative_prompt),
            "negative": str(negative_prompt),
            "seed": seed,
            "image": uploaded[0] if uploaded else "",
            "mask": mask_name or "",
            "width": width,
            "height": height,
            "kind": request.kind,
        }
        built = _substitute_placeholders(copy.deepcopy(workflow), tokens)

        def set_node_inputs(ref: Any, value: Any, default_field: str, *, only_first: bool = False) -> int:
            specs = _node_specs(ref, default_field)
            if only_first and specs:
                specs = specs[:1]
            applied = 0
            for spec in specs:
                node_key = spec["node"]
                if node_key not in built:
                    raise SeasonBackendError(
                        f"ComfyUIEditBackend node_map node {node_key!r} not in workflow"
                    )
                node = built[node_key]
                if not isinstance(node, dict):
                    raise SeasonBackendError(
                        f"ComfyUIEditBackend workflow node {node_key!r} is not an object"
                    )
                inputs = node.get("inputs")
                if not isinstance(inputs, dict):
                    inputs = {}
                    node["inputs"] = inputs
                inputs[spec["input"]] = value
                applied += 1
            return applied

        positive_ref = [node_map.get(k) for k in ("prompt", "positive") if node_map.get(k)]
        if node_map.get("prompt") and node_map.get("positive"):
            positive_ref = [node_map.get("positive")]
        else:
            positive_ref = [r for r in positive_ref if r is not None]
            positive_ref = positive_ref[:1] if positive_ref else []
        if positive_ref:
            set_node_inputs(positive_ref[0], request.prompt, "text")
        if node_map.get("negative"):
            set_node_inputs(node_map.get("negative"), str(negative_prompt), "text")
        if node_map.get("seed"):
            set_node_inputs(node_map.get("seed"), seed, "seed")

        image_ref = None
        for key in ("input_images", "input_image", "images", "image", "ref_images", "ref_image"):
            if node_map.get(key):
                image_ref = node_map.get(key)
                break
        if image_ref is not None:
            specs = _node_specs(image_ref, "image")
            for index, spec in enumerate(specs):
                if index < len(uploaded):
                    set_node_inputs([spec], uploaded[index], "image")
                elif len(uploaded) == 1:
                    set_node_inputs([spec], uploaded[0], "image")
        elif uploaded:
            # No explicit mapping: fill LoadImage nodes in workflow order.
            load_nodes = [
                node_id for node_id in sorted(built)
                if isinstance(built.get(node_id), Mapping)
                and str(built[node_id].get("class_type") or "").lower() in ("loadimage", "load_image")
            ]
            for index, node_id in enumerate(load_nodes):
                if index < len(uploaded):
                    set_node_inputs(node_id, uploaded[index], "image")

        if node_map.get("mask") and mask_name:
            set_node_inputs(node_map.get("mask"), mask_name, "image")
        return built

    def generate(self, request: PortraitRequest) -> bytes:
        if not isinstance(request, PortraitRequest):
            raise SeasonBackendError("ComfyUIEditBackend.generate needs a PortraitRequest")
        config = self._merged_config(request.config)
        if not self._is_configured_enabled(config):
            raise SeasonBackendError("comfyui backend is disabled or not configured")
        workflow = _load_comfy_workflow(config)
        host = self._host(config)
        timeout_s = float(config.get("timeout", self.DEFAULT_TIMEOUT))
        poll_s = float(config.get("poll", config.get("poll_interval", self.DEFAULT_POLL)))
        poll_s = max(0.005, poll_s)
        deadline = time.monotonic() + timeout_s
        upload_timeout = min(30.0, timeout_s)

        def remaining_timeout(cap: float = 30.0) -> float:
            left = deadline - time.monotonic()
            if left <= 0:
                raise SeasonBackendError(f"comfyui backend timed out after {timeout_s:g}s")
            return max(0.05, min(cap, left))

        def http_request(url: str, *, method: str = "GET", data: bytes | None = None,
                         headers: Mapping[str, str] | None = None,
                         req_timeout: float = 30.0) -> bytes:
            req = urlrequest.Request(
                url, data=data, headers=dict(headers or {}), method=method,
            )
            try:
                with urlrequest.urlopen(req, timeout=req_timeout) as response:
                    return response.read()
            except urlerror.HTTPError as exc:
                try:
                    detail = exc.read()[:200].decode("utf-8", "replace")
                except Exception:
                    detail = ""
                raise SeasonBackendError(
                    f"ComfyUI HTTP {exc.code} at {url}: {detail}".rstrip(": ")
                ) from None
            except (urlerror.URLError, TimeoutError, OSError) as exc:
                raise SeasonBackendError(f"ComfyUI request failed at {url}: {exc}") from None

        def upload_image(name: str, image_bytes: bytes) -> str:
            boundary = "----MuPortrait" + uuid.uuid4().hex
            parts: list[bytes] = []
            parts.append(
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="image"; filename="{name}"\r\n'
                "Content-Type: image/png\r\n\r\n".encode("utf-8")
            )
            parts.append(bytes(image_bytes))
            parts.append(b"\r\n")
            parts.append(
                f"--{boundary}\r\n"
                'Content-Disposition: form-data; name="overwrite"\r\n\r\n'
                "true\r\n".encode("utf-8")
            )
            parts.append(f"--{boundary}--\r\n".encode("utf-8"))
            body = b"".join(parts)
            raw = http_request(
                f"{host}/upload/image",
                method="POST",
                data=body,
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
                req_timeout=min(upload_timeout, remaining_timeout(upload_timeout)),
            )
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except Exception:
                return name
            if isinstance(parsed, Mapping):
                uploaded_name = parsed.get("name")
                if uploaded_name:
                    return str(uploaded_name)
            return name

        uploaded: list[str] = []
        for index, ref_bytes in enumerate(request.ref_images):
            uploaded.append(upload_image(f"ref_{index:02d}.png", ref_bytes))

        mask_name: str | None = None
        mask_value = config.get("mask", config.get("mask_image", config.get("mask_path")))
        if mask_value is not None:
            if isinstance(mask_value, (bytes, bytearray)):
                mask_name = upload_image("mask_00.png", bytes(mask_value))
            else:
                mask_text = str(mask_value)
                mask_path = Path(mask_text)
                if mask_path.is_file():
                    mask_name = upload_image("mask_00.png", mask_path.read_bytes())
                elif mask_text.strip():
                    mask_name = mask_text.strip()

        seed = request.seed
        if seed is None:
            raw_seed = config.get("seed", 0)
            try:
                seed = int(raw_seed)
            except (TypeError, ValueError):
                seed = 0
        built_workflow = self._apply_workflow(
            workflow, config, request, uploaded, mask_name, seed,
        )

        prompt_payload = json.dumps({
            "prompt": built_workflow,
            "client_id": str(config.get("client_id") or uuid.uuid4()),
        }).encode("utf-8")
        raw = http_request(
            f"{host}/prompt",
            method="POST",
            data=prompt_payload,
            headers={"Content-Type": "application/json"},
            req_timeout=remaining_timeout(30.0),
        )
        try:
            prompt_response = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise SeasonBackendError(f"ComfyUI /prompt returned invalid JSON: {exc}") from None
        if not isinstance(prompt_response, Mapping) or not prompt_response.get("prompt_id"):
            raise SeasonBackendError("ComfyUI /prompt response has no prompt_id")
        prompt_id = str(prompt_response["prompt_id"])

        node_map = config.get("node_map") or {}
        output_node = _node_id_from_ref(node_map.get("output")) if isinstance(node_map, Mapping) else None
        output_images: list[dict[str, Any]] = []
        last_poll_error: str | None = None
        while time.monotonic() < deadline:
            try:
                history_raw = http_request(
                    f"{host}/history/{urlparse.quote(prompt_id, safe='')}",
                    req_timeout=remaining_timeout(min(10.0, timeout_s)),
                )
                history = json.loads(history_raw.decode("utf-8"))
                last_poll_error = None
            except (SeasonBackendError, json.JSONDecodeError, UnicodeDecodeError) as exc:
                last_poll_error = str(exc)
                history = None
            if isinstance(history, Mapping) and prompt_id in history:
                entry = history.get(prompt_id)
                if isinstance(entry, Mapping):
                    status = entry.get("status")
                    if isinstance(status, Mapping) and str(status.get("status_str") or "").lower() == "error":
                        raise SeasonBackendError(
                            f"ComfyUI prompt {prompt_id} failed: {status.get('messages') or status}"
                        )
                    outputs = entry.get("outputs")
                    if isinstance(outputs, Mapping):
                        if output_node is not None and isinstance(outputs.get(output_node), Mapping):
                            images = outputs[output_node].get("images")
                            if isinstance(images, list) and images:
                                output_images = [img for img in images if isinstance(img, Mapping)]
                        if not output_images:
                            for node_id in sorted(outputs.keys()):
                                node_out = outputs[node_id]
                                if isinstance(node_out, Mapping):
                                    images = node_out.get("images")
                                    if isinstance(images, list) and images:
                                        output_images = [img for img in images if isinstance(img, Mapping)]
                                        if output_images:
                                            break
                if output_images:
                    break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(poll_s, remaining))

        if not output_images:
            detail = f" (last poll error: {last_poll_error})" if last_poll_error else ""
            raise SeasonBackendError(
                f"ComfyUI prompt {prompt_id} timed out after {timeout_s:g}s without an image{detail}"
            )
        image_info = output_images[0]
        filename = image_info.get("filename")
        if not filename:
            raise SeasonBackendError("ComfyUI history output image has no filename")
        params = urlparse.urlencode({
            "filename": str(filename),
            "subfolder": str(image_info.get("subfolder", "") or ""),
            "type": str(image_info.get("type", "output") or "output"),
        })
        image_bytes = http_request(
            f"{host}/view?{params}",
            req_timeout=remaining_timeout(30.0),
        )
        metadata = _validate_image_generic(image_bytes)
        metadata["source"] = str(filename)
        metadata["seed"] = seed
        self.last_metadata = metadata
        return image_bytes


#: Backend registry (plan §2.6).
BACKEND_REGISTRY: dict[str, type] = {
    "codex": CodexSubscriptionBackend,
    "antigravity": AntigravityEditBackend,
    "comfyui": ComfyUIEditBackend,
}


# --- fallback runner ------------------------------------------------------------------------------
def _model_for_backend(backend: Any, route: str, config: Mapping[str, Any]) -> str | None:
    model_for = getattr(backend, "model_for", None)
    if callable(model_for):
        try:
            value = model_for(config)
            if value:
                return str(value)
        except Exception:
            pass
    default_model = getattr(backend, "DEFAULT_MODEL", None)
    if default_model:
        return str(default_model)
    return route


def generate_with_fallback(
    request: PortraitRequest,
    *,
    route_order: Sequence[str] | None = None,
    configs: Mapping[str, Mapping[str, Any]] | None = None,
    enabled: Any = None,
    backend: Any = None,
    route_policy: Any = None,
) -> tuple[bytes, dict[str, Any]]:
    """Generate one portrait pass, falling back along the per-pass route policy.

    With no explicit ``route_order`` or ``backend``, the default order comes from
    ``route_policy`` (Q-Comfy amendment): ``kind="base"`` uses codex → antigravity
    (initial base headshot generation only), while every seasonal edit pass
    (jersey/hair/facial_hair/jewelry/age_up) uses local comfyui → antigravity,
    never Sunburst quota. Explicit ``route_order``/``backend`` overrides are
    honored for backcompat except that an edit pass can never be routed to
    codex: a route order or backend naming codex for an edit pass is refused
    before any call.

    Only backends that report themselves available and are not disabled are
    called. A backend that is unavailable, raises, times out, or returns an
    invalid image is recorded in ``attempts`` and the next route is tried.

    ``backend`` explicitly selects one route (a name or a backend instance); only
    that backend is used (no fallback) and its name is still validated against
    paid/unsupported routes. ``configs`` maps route names to backend configs;
    paid route names or configs naming API keys/tokens/models are refused before
    any call.

    Returns ``(image_bytes, provenance)`` where provenance contains ``route``,
    ``backend``, ``model``, ``prompt_sha256``, ``seed``, ``config_sha256``,
    ``attempts`` (``[{route, ok, error?}]``), ``ref_image_sha256`` and ``size``.
    """
    if not isinstance(request, PortraitRequest):
        raise SeasonBackendError("generate_with_fallback needs a PortraitRequest")
    configs_map = configs or {}
    if not isinstance(configs_map, Mapping):
        raise SeasonBackendError("generate_with_fallback: configs must be a mapping")
    try:
        policy = normalize_route_policy(route_policy)
    except ValueError as exc:
        raise SeasonBackendError(f"generate_with_fallback: {exc}") from None
    # Validate configs keys and request config before any call.
    _validate_config_mapping(request.config, where="request.config")
    for key, cfg in configs_map.items():
        route_key = validate_backend_name(str(key))
        validate_backend_config(route_key, cfg)

    explicit_instance: Any = None
    if backend is not None:
        if isinstance(backend, str):
            route = validate_backend_name(backend, enabled=enabled)
            order = [route]
        elif hasattr(backend, "generate") and hasattr(backend, "name"):
            route = validate_backend_name(str(backend.name), enabled=enabled)
            order = [route]
            explicit_instance = backend
        else:
            raise SeasonBackendError(
                "generate_with_fallback: backend must be a route name or a PortraitBackend instance"
            )
    else:
        if route_order is None:
            order = route_order_for(request.kind, policy)
        else:
            if isinstance(route_order, str):
                route_order = [route_order]
            order = [validate_backend_name(str(name)) for name in route_order]
        # Deduplicate while preserving order.
        seen: set[str] = set()
        order = [r for r in order if not (r in seen or seen.add(r))]

    # JR late tuning M-5319 / audit N-7: edit passes can NEVER reach Sunburst
    # codex quota, even through an explicit route_order or backend override.
    is_base_kind = str(request.kind or "").strip().lower() == "base"
    if not is_base_kind and "codex" in order:
        raise SeasonBackendError(
            f"route order {order!r} names codex for edit pass kind {request.kind!r}; codex "
            "(gpt-image-2.5-sunburst) is reserved for initial base headshot generation only")

    attempts: list[dict[str, Any]] = []
    for route in order:
        if not _route_enabled(route, enabled):
            attempts.append({"route": route, "ok": False, "error": "disabled"})
            continue
        route_cfg_raw = configs_map.get(route) or {}
        effective = copy.deepcopy(dict(request.config))
        effective.update(copy.deepcopy(dict(route_cfg_raw)))
        try:
            effective = validate_backend_config(route, effective)
        except SeasonBackendError as exc:
            attempts.append({"route": route, "ok": False, "error": str(exc)})
            continue

        try:
            if explicit_instance is not None:
                instance = explicit_instance
                available = instance.available(effective)
            else:
                cls = BACKEND_REGISTRY[route]
                instance = cls(effective)
                available = instance.available(effective)
        except Exception as exc:
            attempts.append({"route": route, "ok": False, "error": str(exc)})
            continue
        if not available:
            attempts.append({"route": route, "ok": False, "error": "backend unavailable"})
            continue

        route_request = replace(request, config=effective)
        try:
            image_bytes = instance.generate(route_request)
            _validate_image_generic(image_bytes)
        except Exception as exc:
            attempts.append({"route": route, "ok": False, "error": str(exc)})
            continue
        attempts.append({"route": route, "ok": True})
        provenance = build_provenance(
            route=route,
            backend=route,
            model=_model_for_backend(instance, route, effective),
            prompt=request.prompt,
            seed=request.seed,
            config=effective,
            attempts=attempts,
            ref_images=request.ref_images,
            size=request.size,
        )
        return bytes(image_bytes), provenance

    summary = "; ".join(
        f"{a['route']}: {a.get('error', 'failed')}" for a in attempts
    ) or "no backends configured"
    raise SeasonBackendError(
        f"all portrait backends failed ({summary})", attempts=attempts
    )


__all__ = [
    "CODEX_MODEL",
    "ANTIGRAVITY_MODEL",
    "COMFYUI_DEFAULT_MODEL",
    "COMFYUI_DEFAULT_HOST",
    "PAID_OR_UNSUPPORTED_ROUTES",
    "DEFAULT_ROUTE_ORDER",
    "DEFAULT_BASE_ROUTE_ORDER",
    "DEFAULT_ROUTE_POLICY",
    "route_order_for",
    "normalize_route_policy",
    "PortraitRequest",
    "PortraitBackend",
    "SeasonBackendError",
    "BACKEND_REGISTRY",
    "CodexSubscriptionBackend",
    "AntigravityEditBackend",
    "ComfyUIEditBackend",
    "validate_backend_name",
    "validate_backend_config",
    "generate_with_fallback",
    "config_sha256",
    "config_digest",
    "ref_image_sha256",
    "ref_images_sha256",
    "build_provenance",
    "prompt_sha256",
]
