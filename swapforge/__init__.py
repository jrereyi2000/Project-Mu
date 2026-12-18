"""SwapForge — standalone image/video swapping (Phase S).

Consumes a ForgeCore IdentityPack and target images (W2: image only). Never
imports ``faceforge``, ``tools`` or Project Mu; core modules import the Python
standard library only, with optional swapping dependencies loaded lazily by
the local InsightFace backend.
"""

from __future__ import annotations

__all__ = ["__version__"]
__version__ = "0.1.0"
