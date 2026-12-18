"""Command-line interface for FaceForge.

Same ``draft|prompt|dist|suggest|pools|check`` surface as the original
``tools/likeness.py``, plus ``--beauty`` and ``--identity-pack``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List

from faceforge import style, beauty as beauty_types
from faceforge.compiler import (
    RACE_TONES,
    _base_versions,
    _draw_args,
    _draw_once,
    _emit,
    _expand_fields,
    _field_versions,
    _pairs,
    _pin_summary,
    _prompt_text,
    apply_weights,
    block,
    check,
    default_background,
    default_framing,
    dist,
    load_pools,
    prompt,
    suggest,
)
from faceforge.identity import write_generated_pack


def cmd_prompt(args) -> int:
    """One prompt, or a batch sampled over the features left unpinned."""
    if getattr(args, "weights", None):
        apply_weights(args.weights)
    versions = _base_versions(args)
    varied = _expand_fields(",".join(args.vary), "--vary") if args.vary else ()
    references = _reference_labels(args.ref)
    pinned = _pin_summary(args)
    total = max(1, args.variants)

    chunks: List[str] = []
    for index in range(1, total + 1):
        if varied:
            meta = _draw_once(
                args, args.slug, {**versions, **{name: index for name in varied}})
            note = "vary " + ",".join(varied)
        elif index == 1:
            meta = _draw_once(args, args.slug, versions)
            note = "base"
        else:
            meta = _draw_once(args, f"{args.slug}#{index}", versions)
            note = "new person"
        text = _prompt_text(args, meta, references)
        if getattr(args, "identity_pack", None):
            if total == 1 and not varied:
                pack_dir = write_generated_pack(args.identity_pack, meta, text,
                                                identity_id=args.slug)
            else:
                ident = f"{args.slug}-{index}"
                pack_dir = write_generated_pack(Path(args.identity_pack) / ident,
                                                meta, text, identity_id=ident)
            print(f"wrote IdentityPack metadata to {pack_dir}", file=sys.stderr)
        if total == 1 and not varied:
            chunks.append(text + "\n")
            continue
        header = f"===== {args.slug} · {index}/{total} · {note}"
        if pinned:
            header += f" · {pinned}"
        chunks.append(header + " =====\n" + text + "\n\n")
    _emit("".join(chunks), args.out)
    return 0


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--slug", required=True, help="stable id, seeds the draw")
    parser.add_argument("--persona", default="man", choices=["man", "woman"])
    parser.add_argument("--age", type=int, default=30)
    parser.add_argument("--height", help="6'1 or 73")
    parser.add_argument("--weight", type=float, help="pounds")
    parser.add_argument("--pin", action="append", default=[],
                        metavar="KEY=VALUE",
                        help="tone, hair (whole phrase), texture, hair_length, "
                             "hair_style, hair_color, facial, build, face_shape, "
                             "jaw, nose, mouth, brows, eye_shape, eye_color, "
                             "cheekbones, skin, mark, age_cue, attractiveness, "
                             "body_fat")
    parser.add_argument("--beauty", choices=tuple(beauty_types.TYPES),
                        help="force a baddie type (default: drawn)")
    parser.add_argument("--identity-pack", metavar="DIR",
                        help="write an IdentityPack v1 metadata skeleton "
                             "(identity.json + skin/hair/head_manifest; no "
                             "images rendered) for this draw to DIR")
    parser.add_argument("--attr", metavar="1-10|plain|average|notable|model",
                        help="pin the attractiveness score (same as "
                             "--pin attractiveness=...)")
    parser.add_argument("--version", type=int, default=1)
    parser.add_argument("--hair-version", type=int, default=1)
    parser.add_argument("--face-version", type=int, default=1)
    parser.add_argument("--body-version", type=int, default=1)
    parser.add_argument("--reroll", action="append", default=[],
                        metavar="FIELD[,FIELD]=N",
                        help="re-roll the named features and leave the rest: "
                             "hair, tone, body, facial, face, eyes, all, or a "
                             "single feature such as jaw, nose, mouth, brows, "
                             "eye_shape, eye_color, cheekbones, skin, mark, "
                             "attractiveness; repeatable and comma-separated")
    parser.add_argument("--keep", action="append", default=[],
                        metavar="FIELD[,FIELD]",
                        help="hold features at their first draw while --reroll "
                             "moves the rest (eyes, face, hair, …)")
    parser.add_argument("--garment", default=style.DEFAULT_GARMENT,
                        choices=sorted(style.GARMENTS),
                        help="tee (white), tee-grey (mid-tone, keeps an edge "
                             "against white or alpha) or jersey")
    parser.add_argument("--background", default=None,
                        choices=sorted(style.BACKGROUNDS),
                        help="backdrop: transparent for a woman (default), "
                             "grey for a man (default), or white")
    parser.add_argument("--framing", default=None,
                        choices=sorted(style.FRAMINGS),
                        help="how much of the person is in frame: a head with "
                             "shoulders, or a head and neck with no garment")
    parser.add_argument("--role", default=None,
                        help="what the subject is, e.g. 'reporter' (default: the "
                             "persona, 'man' or 'woman')")
    parser.add_argument("--body-fat", type=float, metavar="PCT",
                        help="body-fat percentage, the fitness axis: drives the "
                             "build, the face shape and cheek fullness (with a "
                             "height it also sets the weight)")
    parser.add_argument("--only", action="append", default=[],
                        metavar="FIELD=V1|V2",
                        help="restrict a feature to a subset of values for this "
                             "run, e.g. --only eye_shape=hooded|deep-set; weight "
                             "an option with :N (--only eye_shape=hooded:3|deep-set); "
                             "repeat for more fields; a value the table does not "
                             "carry is accepted as written")
    parser.add_argument("--weights", metavar="FILE.json",
                        help="override table weights for this run")
    parser.add_argument("--race", help="race mix to sample from: "
                                       + ", ".join(sorted(RACE_TONES))
                                       + ". A comma list blends them into one "
                                         "person (mixed-race: "
                                         "black-american:3,white-american:1); a "
                                         "pipe pool picks one per draw "
                                         "(black-american|white-american:2)")
    parser.add_argument("--no-race-in-prompt", dest="race_in_prompt",
                        action="store_false", default=True,
                        help="leave the race out of the prompt text (it is "
                             "named by default: tone alone does not render a face)")
    parser.add_argument("--json", action="store_true")


def _reference_labels(values: Sequence[str]) -> List[str]:
    """``--ref "the subject's mother=photo.png"`` -> 'image 1 is the subject's mother'."""
    labels = list(_pairs(values))
    return [f"image {index} is {label}" for index, label in enumerate(labels, 1)]


def cmd_draft(args) -> int:
    meta = _draw_args(args)
    references = _reference_labels(args.ref)
    text = prompt(meta, garment=args.garment, role=args.role,
                  reference_labels=references,
                  race_in_prompt=args.race_in_prompt,
                  background=args.background, framing=args.framing)
    if getattr(args, "identity_pack", None):
        pack_dir = write_generated_pack(args.identity_pack, meta, text,
                                        identity_id=args.slug)
        print(f"wrote IdentityPack metadata to {pack_dir}", file=sys.stderr)
    if args.json:
        print(json.dumps({"meta": meta, "prompt": text}, indent=2))
        return 0
    rendered = block(meta, text, garment=args.garment, references=references,
                     settings={"background": args.background
                               or default_background(args.persona),
                               "framing": args.framing
                               or default_framing(args.persona)})
    if args.out and args.out != "-":
        Path(args.out).write_text(rendered + "\n", encoding="utf-8")
        print(f"wrote block to {args.out}", file=sys.stderr)
    else:
        print(rendered)
    return 0


def cmd_pools(args) -> int:
    pools = load_pools()
    if args.field:
        key = args.field.strip().lower().replace("-", "_")
        pools = {key: pools.get(key, {})}
    if args.json:
        print(json.dumps(pools, indent=2))
        return 0
    found = 0
    for field, names in pools.items():
        if not names:
            continue
        print(f"{field}:")
        for name, entries in names.items():
            found += 1
            print(f"  @{name} ({len(entries)})")
            for entry in entries:
                label = entry if isinstance(entry, str) else " × ".join(map(str, entry))
                print(f"    {label}")
    if not found:
        print("no pools defined")
    return 0


def cmd_suggest(args) -> int:
    try:
        rows = suggest(args.field, race=args.race, persona=args.persona,
                       age=args.age)
    except ValueError as error:
        raise SystemExit(str(error))
    total = sum(weight for _, weight in rows) or 1.0
    if args.json:
        print(json.dumps([{"value": value, "weight": weight}
                          for value, weight in rows], indent=2))
        return 0
    print(f"{args.field} ({len(rows)} values"
          + (f" · {args.race}" if args.race else "") + ")")
    for value, weight in sorted(rows, key=lambda row: -row[1]):
        print(f"  {value:<52}{weight:>6.1f}  {100 * weight / total:5.1f}%")
    return 0


def cmd_dist(args) -> int:
    if args.weights:
        apply_weights(args.weights)
    counts = dist(args.n, persona=args.persona, age=args.age, seed=args.seed,
                  race=args.race)
    if args.json:
        print(json.dumps({field: dict(counter)
                          for field, counter in counts.items()}, indent=2))
        return 0
    total = args.n
    print(f"--- {total} draws · {args.persona} · age {args.age} ---")
    for field in ("tone", "texture", "hair_color", "facial", "build",
                  "eye_color", "face_shape", "mark", "attractiveness"):
        print(f"{field}:")
        for value, count in counts[field].most_common():
            print(f"  {value:<26}{count:>5}  ({100 * count / total:4.1f}%)")
    print(f"hair looks: {len(counts['hair'])} distinct of {total}")
    for value, count in counts["hair"].most_common(8):
        print(f"  {value:<52}{count:>5}")
    return 0


def cmd_check(args) -> int:
    text = sys.stdin.read() if args.file == "-" else open(
        args.file, encoding="utf-8").read()
    problems = check(text)
    for problem in problems:
        print(f"problem  {problem}")
    print(f"{len(problems)} problem(s)")
    return 1 if problems else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    draft = sub.add_parser("draft", help="likeness block + prompt")
    _add_common(draft)
    draft.add_argument("--ref", action="append", default=[], metavar="LABEL=PATH")
    draft.add_argument("--out", metavar="FILE",
                       help="write the block to FILE ('-' for stdout)")
    draft.set_defaults(func=cmd_draft)

    prompt_cmd = sub.add_parser("prompt", help="the prompt alone")
    _add_common(prompt_cmd)
    prompt_cmd.add_argument("--ref", action="append", default=[], metavar="LABEL=PATH")
    prompt_cmd.add_argument("--variants", type=int, default=1,
                            help="how many prompts to emit")
    prompt_cmd.add_argument("--vary", action="append", default=[],
                            metavar="FIELD[,FIELD]",
                            help="sample only these features across the "
                                 "variants and hold the rest (pins still hold); "
                                 "without it every variant is a new person")
    prompt_cmd.add_argument("--out", metavar="FILE",
                            help="write the prompts to FILE ('-' for stdout)")
    prompt_cmd.set_defaults(func=cmd_prompt)

    check_cmd = sub.add_parser("check", help="validate a likeness block")
    check_cmd.add_argument("--file", required=True, help="path, or - for stdin")
    check_cmd.set_defaults(func=cmd_check)

    pools_cmd = sub.add_parser("pools", help="named value pools for --only")
    pools_cmd.add_argument("--field", help="only this field's pools")
    pools_cmd.add_argument("--json", action="store_true")
    pools_cmd.set_defaults(func=cmd_pools)

    suggest_cmd = sub.add_parser("suggest", help="the values a field can take")
    suggest_cmd.add_argument("--field", required=True)
    suggest_cmd.add_argument("--race")
    suggest_cmd.add_argument("--persona", default="woman", choices=["man", "woman"])
    suggest_cmd.add_argument("--age", type=int, default=30)
    suggest_cmd.add_argument("--json", action="store_true")
    suggest_cmd.set_defaults(func=cmd_suggest)

    dist_cmd = sub.add_parser("dist", help="sample N draws and print the spread")
    dist_cmd.add_argument("--n", type=int, default=400)
    dist_cmd.add_argument("--persona", default="man", choices=["man", "woman"])
    dist_cmd.add_argument("--age", type=int, default=30)
    dist_cmd.add_argument("--seed", default="sample")
    dist_cmd.add_argument("--race", help="skin-tone mix to sample from")
    dist_cmd.add_argument("--weights", metavar="FILE.json")
    dist_cmd.add_argument("--json", action="store_true")
    dist_cmd.set_defaults(func=cmd_dist)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())