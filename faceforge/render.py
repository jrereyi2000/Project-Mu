"""Optional head rendering interface for FaceForge.

W1 is a behavior-preserving extraction: no image renderer is wired in and no
image batch runs. The core compiler and CLI stay stdlib-only; a renderer (for
example a local image model) is an optional dependency plugged in later. Until
one is installed, ``render_head`` raises a named ``BackendUnavailableError``.
"""

from __future__ import annotations

from typing import Any, Mapping

from forgecore.errors import BackendUnavailableError


def available_renderers() -> list[str]:
    """Renderer names this installation can use (none in W1)."""
    return []


def render_head(prompt: str, out_path: str, *, meta: Mapping[str, Any] | None = None,
                renderer: str = "auto") -> str:
    """Render one headshot prompt to ``out_path`` with an optional renderer.

    No renderer ships with W1, so this fails closed with a named error rather
    than guessing or shelling out. A later wave supplies the concrete backend.
    """
    available = available_renderers()
    if not available:
        raise BackendUnavailableError(
            "no FaceForge renderer is installed (W1 is extraction only; "
            "renderers are optional)")
    raise BackendUnavailableError(
        f"unknown FaceForge renderer {renderer!r}; available: {available}")


__all__ = ["available_renderers", "render_head"]
