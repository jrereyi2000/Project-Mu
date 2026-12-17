#!/usr/bin/env python3
"""Deterministic full-body reference compiler.

    python3 -m tools.body_likeness prompt --slug bod1 --sex female --age 20 \
        --curve anime --variants 10 --out body_profiles_1.json
    python3 -m tools.body_likeness draw --slug bod1 --sex male --age 25 --json

No images are rendered here; the profile/prompt files feed a renderer.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

from headshots.body import compile as compiler
from headshots.body import latents, stylize, tables

ROOT = Path(__file__).resolve().parent.parent

PROFILES = {
    "college_women_20": {"sex": "female", "age": 20, "curve": "glam",
                         "detail": "full"},
    "college_women_20_anime": {"sex": "female", "age": 20, "curve": "anime",
                               "detail": "core"},
    "college_women_20_human_max": {"sex": "female", "age": 20, "curve": "human_max",
                                   "detail": "core"},
}


def pairs(values: Sequence[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for value in values or ():
        if "=" not in value:
            raise SystemExit(f"expected axis=value, got {value!r}")
        key, _, val = value.partition("=")
        out[key.strip().lower().replace("-", "_")] = val.strip()
    return out


def pools(values: Sequence[str]) -> Dict[str, List[Tuple[str, float]]]:
    out: Dict[str, List[Tuple[str, float]]] = {}
    for value in values or ():
        if "=" not in value:
            raise SystemExit(f"expected axis=v1:w|v2, got {value!r}")
        axis, _, raw = value.partition("=")
        axis = axis.strip().lower().replace("-", "_")
        items: List[Tuple[str, float]] = []
        for chunk in raw.split("|"):
            chunk = chunk.strip()
            if not chunk:
                continue
            name, weight = chunk, 1.0
            if ":" in chunk:
                head, _, tail = chunk.rpartition(":")
                try:
                    weight = float(tail)
                    name = head.strip()
                except ValueError:
                    pass
            items.append((name, weight))
        if not items:
            raise SystemExit(f"--only {axis}: no values")
        out[axis] = items
    return out


def build(args, index: int) -> dict:
    profile = PROFILES.get(getattr(args, "profile", "") or "", {})
    sex = args.sex or profile.get("sex") or "female"
    age = args.age if args.age is not None else int(profile.get("age", 20))
    curve = args.curve or profile.get("curve") or "natural"
    pins = pairs(args.pin)
    if args.height:
        pins["height"] = str(args.height)
    if args.body_fat:
        pins["body_fat"] = str(args.body_fat)
    return latents.draw(args.slug, sex=sex, age=age, curve=curve, pins=pins,
                        only=pools(args.only), version=args.version, index=index)


def cmd_prompt(args) -> int:
    if args.detail == "full" and (args.curve or "") in ("human_max", "bbl", "anime", "anime_max"):
        args.detail = "core"
    rows = [build(args, i) for i in range(1, max(1, args.variants) + 1)]
    text = compiler.profiles_text(rows, detail=args.detail)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {len(rows)} prompt(s) to {args.out}", file=sys.stderr)
    else:
        print(text, end="")
    if args.profiles_out:
        Path(args.profiles_out).write_text(json.dumps(rows, indent=2), encoding="utf-8")
        print(f"wrote {len(rows)} profile(s) to {args.profiles_out}", file=sys.stderr)
    return 0


def cmd_draw(args) -> int:
    row = build(args, 1)
    if args.out:
        Path(args.out).write_text(json.dumps(row, indent=2), encoding="utf-8")
        print(f"wrote {args.out}", file=sys.stderr)
    if args.json or not args.out:
        print(json.dumps(row, indent=2))
    print(compiler.compile_profile(row, detail=args.detail), file=sys.stderr)
    return 0


def cmd_suggest(args) -> int:
    values = tables.allowed(args.axis, args.sex)
    if not values:
        raise SystemExit(f"no axis {args.axis!r} for {args.sex}")
    for value in values:
        print(f"{value}\t{tables.WEIGHTS[args.sex][args.axis][value]}")
    return 0


def cmd_dist(args) -> int:
    counts: Dict[str, Counter] = {}
    for i in range(1, args.n + 1):
        p = latents.draw(f"{args.seed}-{i}", sex=args.sex, age=args.age,
                         curve=args.curve, only=pools(args.only))
        fields = [("composition", "fat_pct_band"), ("regions", "waist_width"),
                  ("regions", "hip_width"), ("regions", "glute_size"),
                  ("regions", "bust_size")]
        for block, key in fields:
            value = p.get(block, {}).get(key)
            if value:
                counts.setdefault(key, Counter())[value] += 1
    for key, counter in counts.items():
        print(key + ": " + ", ".join(f"{v}={n}" for v, n in counter.most_common()))
    return 0


def cmd_check(args) -> int:
    p = build(args, 1)
    text = compiler.compile_profile(p, detail=args.detail)
    problems = []
    for token in ("head-to-toe", "transparent", "barefoot", "photograph"):
        if token not in text:
            problems.append(f"missing {token}")
    if p["constraints"]["violations"]:
        problems.extend(p["constraints"]["violations"])
    print(json.dumps({"problems": problems, "hash": compiler.prompt_hash(text),
                      "profile": p["meta"]["id"]}, indent=2))
    return 1 if problems else 0


def add_common(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--slug", default="body")
    ap.add_argument("--sex", choices=("female", "male"))
    ap.add_argument("--age", type=int)
    ap.add_argument("--curve", choices=stylize.profile_names())
    ap.add_argument("--profile", choices=tuple(PROFILES))
    ap.add_argument("--only", action="append", default=[],
                    help="axis=v1:w|v2 — restrict a draw")
    ap.add_argument("--pin", action="append", default=[], help="axis=value")
    ap.add_argument("--height", type=float)
    ap.add_argument("--body-fat", type=float)
    ap.add_argument("--detail", choices=("core", "full", "clinical"), default="full")
    ap.add_argument("--version", type=int, default=1)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("prompt", help="profiles file for a renderer")
    add_common(p)
    p.add_argument("--variants", type=int, default=1)
    p.add_argument("--out", metavar="FILE")
    p.add_argument("--profiles-out", metavar="FILE")
    p.set_defaults(func=cmd_prompt)

    d = sub.add_parser("draw", help="one profile JSON")
    add_common(d)
    d.add_argument("--out")
    d.add_argument("--json", action="store_true")
    d.set_defaults(func=cmd_draw)

    s = sub.add_parser("suggest", help="values for an axis")
    s.add_argument("axis")
    s.add_argument("--sex", choices=("female", "male"), default="female")
    s.set_defaults(func=cmd_suggest)

    dist = sub.add_parser("dist", help="sample N and print the spread")
    dist.add_argument("--n", type=int, default=200)
    dist.add_argument("--seed", default="sample")
    dist.add_argument("--sex", choices=("female", "male"), default="female")
    dist.add_argument("--age", type=int, default=20)
    dist.add_argument("--curve", choices=stylize.profile_names(), default="natural")
    dist.add_argument("--only", action="append", default=[])
    dist.set_defaults(func=cmd_dist)

    c = sub.add_parser("check", help="compile and check one draw")
    add_common(c)
    c.set_defaults(func=cmd_check)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
