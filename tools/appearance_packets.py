"""Build per-job appearance-edit packets for local/subscription routes, and ingest the results.

Each packet is run offline either locally in ComfyUI (primary) or in an
Antigravity subscription session (``agy``/``agy2``, Nano Banana 3 image edit);
the Codex subscription image-tool pattern in ``tools/headshot_batch_codex.py``
is an equivalent manual alternative. Never use a paid API key or token.

Packets live under ``appearances/packets/<job>/`` (git-ignored): the ordered
input images, ``prompt.txt``, ``save_as.txt`` and a one-page ``packet.md`` with
the exact steps. ``index.csv`` lists every pending job.

After a run, save the result as ``save_as``, drop it in
``appearances/_drops/`` and run::

    python3 -m tools.appearance_packets ingest --route comfyui

which verifies the PNG, moves it to the canonical output path, records the
provenance entry with the actual route/model and refreshes the preview.

Usage:
    python3 -m tools.appearance_packets build [--character SLUG]
    python3 -m tools.appearance_packets ingest [--dir PATH] [--route {comfyui,agy,codex}] [--model MODEL]
    python3 -m tools.appearance_packets status
"""

from __future__ import annotations

import argparse
import csv
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "docs" / "canonical_profiles" / "appearances"
PACKETS = APP / "packets"
DROPS = APP / "_drops"
sys.path.insert(0, str(ROOT))
import tools.character_sheets as cs  # noqa: E402


def pending(character: str | None = None) -> list[dict]:
    found = []
    for manifest in cs.manifests(character):
        for job in cs.jobs_for(manifest):
            if Path(job["output"]).exists():
                continue
            found.append(job)
    return found


def build(character: str | None = None) -> int:
    PACKETS.mkdir(parents=True, exist_ok=True)
    DROPS.mkdir(parents=True, exist_ok=True)
    rows = []
    sheet = []
    for job in pending(character):
        missing = [p for p in job["inputs"] if not Path(p).exists()]
        if missing:
            print(f"skip    {job['id']} (missing {Path(missing[0]).name})")
            continue
        slug, name = job["id"].split("/", 1)
        folder = PACKETS / job["id"].replace("/", "__")
        folder.mkdir(parents=True, exist_ok=True)
        images = []
        for index, source in enumerate(job["inputs"], 1):
            source_path = Path(source)
            target = folder / f"{index:02d}_{source_path.name}"
            if not target.exists():
                shutil.copy2(source_path, target)
            images.append(target.name)
        (folder / "prompt.txt").write_text(job["prompt"] + "\n")
        save_as = Path(job["output"]).name
        (folder / "save_as.txt").write_text(save_as + "\n")
        output_rel = str(Path(job["output"]).relative_to(ROOT))
        (folder / "packet.md").write_text(
            f"# {job['id']}\n\n"
            f"**Route:** Local ComfyUI image edit (primary) or an offline subscription image session "
            f"(Antigravity `agy` Nano Banana 3; Codex subscription image-tool pattern in "
            f"`tools/headshot_batch_codex.py`). Never a paid API key or token.\n"
            f"**Save as:** `{save_as}`\n"
            f"**Final path:** `{output_rel}`\n\n"
            f"## Use these images, in this order\n\n"
            + "\n".join(
                f"{i}. `{name}`" for i, name in enumerate(images, 1)
            )
            + "\n\n## Prompt (use exactly)\n\n```\n"
            + job["prompt"]
            + "\n```\n\n## Steps\n\n"
            f"1. Run the job locally in ComfyUI (or in an offline Antigravity subscription `agy` "
            f"session / the Codex subscription image tool) with the ordered images above "
            f"(image 1 = subject).\n"
            f"2. Paste the prompt exactly.\n"
            f"3. Run once and save the result.\n"
            f"4. Name the result `{save_as}`.\n"
            f"5. Drop it in `{DROPS.relative_to(ROOT)}/`.\n"
            f"6. Run `python3 -m tools.appearance_packets ingest --route <comfyui|agy|codex>`.\n"
        )
        rows.append(
            {
                "job": job["id"],
                "character": slug,
                "job_name": name,
                "images": " ; ".join(images),
                "save_as": save_as,
                "output": output_rel,
            }
        )
        sheet.append(
            {
                "job": job["id"],
                "folder": folder.name,
                "images": images,
                "save_as": save_as,
                "output": output_rel,
                "prompt": job["prompt"],
            }
        )
        print(f"packet  {folder}")
    with (PACKETS / "index.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()) if rows else
                                ["job", "character", "job_name", "images", "save_as", "output"])
        writer.writeheader()
        writer.writerows(rows)
    write_prompt_sheet(sheet)
    return len(rows)


def write_prompt_sheet(sheet: list[dict]) -> None:
    """One copy-paste file with every prompt and its save-as name."""
    lines = [
        f"# Appearance prompts ({len(sheet)} pending)",
        "",
        "Run each job locally in ComfyUI or in an offline Antigravity subscription",
        "session (`agy`; Codex subscription image-tool pattern in",
        "tools/headshot_batch_codex.py) - never a paid API key or token. Use the",
        "images in the order listed, use the prompt exactly, run once, save the",
        "result under the save-as name, drop it in",
        "`docs/canonical_profiles/appearances/_drops/` and run",
        "`python3 -m tools.appearance_packets ingest`.",
        "",
        "---",
        "",
    ]
    for item in sheet:
        lines += [
            f"## {item['job']}",
            f"Packet: `{item['folder']}/`  ·  Save as: `{item['save_as']}`",
            "",
            "Images, in this order:",
        ]
        lines += [f"{i}. `{name}`" for i, name in enumerate(item["images"], 1)]
        lines += [
            "",
            "```",
            item["prompt"],
            "```",
            "",
            "---",
            "",
        ]
    (PACKETS / "prompts.md").write_text("\n".join(lines))


def make_zips() -> None:
    by_character: dict[str, list[Path]] = {}
    for folder in sorted(p for p in PACKETS.iterdir() if p.is_dir()):
        slug = folder.name.split("__", 1)[0]
        by_character.setdefault(slug, []).append(folder)
    for slug, folders in by_character.items():
        target = PACKETS / f"{slug}.zip"
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            for folder in folders:
                for path in sorted(folder.iterdir()):
                    archive.write(path, f"{folder.name}/{path.name}")
        print(f"zip     {target}")


def match(name: str, jobs: list[dict]) -> dict | None:
    for job in jobs:
        if Path(job["output"]).name == name:
            return job
    stem = Path(name).stem
    for job in jobs:
        job_stem = Path(job["output"]).name
        if stem == job_stem or stem == job["id"].replace("/", "__"):
            return job
    return None


def ingest(directory: Path, route: str = "comfyui", model: str | None = None) -> int:
    route = (route or "").strip().lower()
    if route not in cs.ROUTE_MODELS:
        known = ", ".join(sorted(cs.ROUTE_MODELS))
        raise SystemExit(f"unknown ingest route {route!r}; choose one of: {known}")
    model = model or cs.ROUTE_MODELS[route]
    jobs = [job for manifest in cs.manifests() for job in cs.jobs_for(manifest)]
    if not directory.exists():
        print(f"no drop folder: {directory}")
        return 1
    moved = 0
    unmatched = 0
    for path in sorted(directory.iterdir()):
        if not path.is_file() or path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
            continue
        job = match(path.name, jobs)
        if not job:
            print(f"unmatched  {path.name}")
            unmatched += 1
            continue
        with path.open("rb") as handle:
            is_png = handle.read(8) == b"\x89PNG\r\n\x1a\n"
        target = Path(job["output"])
        target.parent.mkdir(parents=True, exist_ok=True)
        if is_png:
            shutil.move(str(path), target)
        else:
            from PIL import Image
            Image.open(path).convert("RGBA").save(target, "PNG")
            path.unlink()
        slug, name = job["id"].split("/", 1)
        subprocess.run(
            [sys.executable, "-m", "tools.character_sheets", "record",
             "--character", slug, "--job", name, "--run", route, "--model", model],
            cwd=ROOT, stdout=subprocess.DEVNULL, check=False,
        )
        try:
            from PIL import Image
            image = Image.open(target).convert("RGBA")
            image.thumbnail((512, 512), Image.LANCZOS)
            preview = target.parent.parent / "previews" / (target.stem + ".webp")
            preview.parent.mkdir(exist_ok=True)
            image.save(preview, "WEBP", quality=84, method=6)
        except Exception as exc:
            print(f"preview failed {target}: {exc}")
        print(f"ingested   {path.name} -> {target.relative_to(ROOT)}")
        moved += 1
    print(f"{moved} ingested, {unmatched} unmatched")
    return 0


def status() -> int:
    rows = pending()
    print(f"{len(rows)} pending")
    for job in rows:
        print(f"  {job['id']}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    build_p = sub.add_parser("build")
    build_p.add_argument("--character")
    build_p.add_argument("--zip", action="store_true")
    ingest_p = sub.add_parser("ingest")
    ingest_p.add_argument("--dir", default=str(DROPS))
    ingest_p.add_argument("--route", choices=tuple(cs.ROUTE_MODELS), default="comfyui",
                          help="where the images were made (default comfyui; agy/Codex subscription sessions)")
    ingest_p.add_argument("--model", default=None,
                          help="override the route's provenance model (default: local-comfyui-edit/nano-banana-3/codex-image)")
    sub.add_parser("status")
    args = parser.parse_args(argv)
    if args.command == "build":
        count = build(args.character)
        if args.zip:
            make_zips()
        print(f"{count} packet(s) in {PACKETS}")
        return 0
    if args.command == "ingest":
        return ingest(Path(args.dir), route=args.route, model=args.model)
    return status()


if __name__ == "__main__":
    sys.exit(main())
