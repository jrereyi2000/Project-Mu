"""Compatibility shim: the likeness compiler lives in ``faceforge`` now.

``python3 -m tools.likeness ...`` keeps working through ``faceforge.cli`` and
``from tools import likeness`` exposes the exact ``faceforge.compiler`` module
object, so existing callers (including tests that monkeypatch module tables)
see one shared state.
"""

from __future__ import annotations

import sys

if __name__ == "__main__":
    from faceforge.cli import main

    sys.exit(main())
else:
    from faceforge import compiler as _compiler

    # One module object: tools.likeness IS faceforge.compiler.
    sys.modules[__name__] = _compiler
