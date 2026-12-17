#!/usr/bin/env python3
"""Codex batch runner for body-reference profiles.

Thin body-defaulted wrapper over tools/headshot_batch_codex.py: same resume
rules, manifests and imagegen call, with the body output folder and prefix.

    python3 -m tools.body_batch_codex --profiles body_profiles_1.json \
        --name-prefix body1 --manifest manifest_body1.json --batch 5
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.headshot_batch_codex import main as headshot_main  # noqa: E402


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    has_out = "--out" in argv
    if not has_out:
        argv = ["--out", str(ROOT / "data" / "headshots" / "college_women_bodies")] + argv
    if "--name-prefix" not in argv:
        argv = ["--name-prefix", "body"] + argv
    return headshot_main(argv)


if __name__ == "__main__":
    sys.exit(main())
