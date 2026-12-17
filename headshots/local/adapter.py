"""Integration adapter for routing headshot generation to local backends.

Local generation is the only headshot path. This adapter keeps the legacy
``USE_LOCAL_HEADSHOTS``/``LOCAL_HEADSHOTS`` environment hooks and provides
patch/unpatch helpers so offline scripts can force a specific local backend
(for example ``backend="mock"``) on ``headshots.make_headshot`` and
``headshots.rookie_headshots``.
"""

from __future__ import annotations

import functools
import logging
import os
from typing import Any, Callable, Dict, Optional

from headshots.local.generator import generate_headshot

logger = logging.getLogger("headshots.local.adapter")

ENV_VARS = ("USE_LOCAL_HEADSHOTS", "LOCAL_HEADSHOTS")
TRUE_VALUES = {"1", "true", "yes", "on", "t"}
DEFAULT_LOCAL_BACKEND = "comfyui"

_ORIGINAL_MAKE_HEADSHOT: Optional[Callable] = None
_ORIGINAL_ROOKIE_GENERATE: Optional[Callable] = None


def is_local_headshots_enabled() -> bool:
    """Check whether local headshot generation is enabled via environment variables."""
    for var in ENV_VARS:
        val = os.environ.get(var, "").strip().lower()
        if val in TRUE_VALUES:
            return True
    return False


def get_local_generator_if_enabled() -> Optional[Callable[..., bytes]]:
    """Return local generator callable if enabled by environment, otherwise None."""
    if not is_local_headshots_enabled():
        return None

    backend_name = os.environ.get("LOCAL_HEADSHOT_BACKEND")

    @functools.wraps(generate_headshot)
    def _local_gen(
        prompt: str,
        ref_image: Optional[bytes] = None,
        seed: Optional[int] = None,
        size: int = 1024,
        backend: Optional[str] = backend_name,
        config: Optional[Dict[str, Any]] = None,
    ) -> bytes:
        return generate_headshot(
            prompt=prompt,
            ref_image=ref_image,
            seed=seed,
            size=size,
            backend=backend or backend_name or DEFAULT_LOCAL_BACKEND,
            config=config,
        )

    return _local_gen


def patch_headshot_generator(
    target_modules: Optional[list] = None,
    force: bool = False,
    backend: Optional[str] = None,
) -> bool:
    """Patch `make_headshot` and `rookie_headshots` to force a local backend.

    Args:
        target_modules: Optional list of module objects to patch (unused for
                        compatibility; the known headshot modules are patched).
        force: If True, patch regardless of environment variable setting.
        backend: Optional local backend override passed to generate_headshot.

    Returns:
        bool: True if patched, False otherwise.
    """
    global _ORIGINAL_MAKE_HEADSHOT, _ORIGINAL_ROOKIE_GENERATE

    if not force and not is_local_headshots_enabled():
        return False

    forced_backend = backend

    # 1. Patch headshots.make_headshot if available
    try:
        import headshots.make_headshot as m_make
        if _ORIGINAL_MAKE_HEADSHOT is None:
            _ORIGINAL_MAKE_HEADSHOT = m_make.make_headshot
        orig_make = _ORIGINAL_MAKE_HEADSHOT

        def patched_make_headshot(
            name: str,
            team: str,
            pos: str,
            height: str,
            weight: Any,
            age: Any,
            ref_image_bytes: Optional[bytes] = None,
            out: Optional[str] = None,
            backend: Optional[str] = None,
        ) -> str:
            chosen_backend = backend or forced_backend
            return orig_make(
                name=name,
                team=team,
                pos=pos,
                height=height,
                weight=weight,
                age=age,
                ref_image_bytes=ref_image_bytes,
                out=out,
                backend=chosen_backend,
            )

        m_make.make_headshot = patched_make_headshot
        logger.info("Patched headshots.make_headshot with local generator.")
    except Exception as e:
        logger.warning("Could not patch headshots.make_headshot: %s", e)

    # 2. Patch headshots.rookie_headshots if available
    try:
        import headshots.rookie_headshots as r_make
        if hasattr(r_make, "generate_player_headshot"):
            if _ORIGINAL_ROOKIE_GENERATE is None:
                _ORIGINAL_ROOKIE_GENERATE = r_make.generate_player_headshot
            orig_generate = _ORIGINAL_ROOKIE_GENERATE

            def patched_generate_player_headshot(
                player: Dict[str, Any],
                static_dir: Optional[str] = None,
                backup_dir: Optional[str] = None,
                max_retries: int = 3,
                ref_image_bytes: Optional[bytes] = None,
                backend: Optional[str] = None,
                **kwargs: Any,
            ) -> str:
                chosen_backend = backend or forced_backend
                call_kwargs: Dict[str, Any] = dict(kwargs)
                if static_dir is not None:
                    call_kwargs["static_dir"] = static_dir
                if backup_dir is not None:
                    call_kwargs["backup_dir"] = backup_dir
                call_kwargs["max_retries"] = max_retries
                call_kwargs["ref_image_bytes"] = ref_image_bytes
                call_kwargs["backend"] = chosen_backend
                return orig_generate(player, **call_kwargs)

            r_make.generate_player_headshot = patched_generate_player_headshot
            logger.info("Patched headshots.rookie_headshots.generate_player_headshot with local generator.")
    except Exception as e:
        logger.warning("Could not patch headshots.rookie_headshots: %s", e)

    return True


def unpatch_headshot_generator() -> None:
    """Restore original generator functions in headshot modules."""
    global _ORIGINAL_MAKE_HEADSHOT, _ORIGINAL_ROOKIE_GENERATE

    if _ORIGINAL_MAKE_HEADSHOT is not None:
        try:
            import headshots.make_headshot as m_make
            m_make.make_headshot = _ORIGINAL_MAKE_HEADSHOT
        except Exception:
            pass
        _ORIGINAL_MAKE_HEADSHOT = None

    if _ORIGINAL_ROOKIE_GENERATE is not None:
        try:
            import headshots.rookie_headshots as r_make
            r_make.generate_player_headshot = _ORIGINAL_ROOKIE_GENERATE
        except Exception:
            pass
        _ORIGINAL_ROOKIE_GENERATE = None
