#!/usr/bin/env python3
"""Re-hair existing headshots with Codex's built-in image editor.

Each job attaches a source headshot to a fresh `codex exec` session (`-i`),
tells the isolated worker to call its built-in imagegen tool once to change
only the hairstyle, and copies the newest PNG from
`~/.codex/generated_images/<thread_id>/` to `<out>/<prefix>_<id>.png`.
The edit prompt is saved as `prompts/<prefix>_<id>.txt` so the picker's P
panel shows what changed (old style -> new style), and the manifest lives in
`<out>/manifest_<prefix>.json`. Resume-safe: existing destination PNGs are
skipped. Flat `--batch` worker pool, `--only` by job id, `--dry-run`.

Plan JSON (written by the audit/plan step):
    {"jobs": [{"id": "baddie4_16", "source": "path/to.png",
               "bucket": "mids", "race": "east-asian",
               "old_style": "a tousled pixie", "new_style": "a wavy lob",
               "texture": "wavy", "hair_color": "dark brown"}, ...]}
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.headshot_batch_codex import (  # noqa: E402
    generated_images_dir, load_manifest, newest_png, save_manifest)

EDIT_SCAFFOLD = """You are an isolated image-editing worker. Do not read AGENTS.md, \
CLAUDE.md, PROJECT_SPEC.md, the agent board, or any repository file. Do not run \
git, list directories, edit files, search the web, or ask questions. Do not load \
any project instructions.

The attached image is a headshot. Your only task:
1. Use the built-in image generation tool (image_gen / imagegen) exactly once, \
not the CLI fallback script and not Python. Set transparent_background to true.
2. Edit the attached image using this instruction, changing nothing else:

---EDIT---
{instruction}
---END EDIT---

3. If the tool succeeds, reply with exactly: DONE
4. If the tool fails or refuses, reply with exactly: FAILED: <short reason>
Do not generate a second image. Do not attempt to save or copy any file.
"""


def build_instruction(job: dict) -> str:
    """The hair-only edit instruction handed to the imagegen tool."""
    old_style = job.get("old_style") or "her current hairstyle"
    new_style = job.get("new_style") or "a new hairstyle"
    keep = []
    if job.get("hair_color"):
        keep.append(f"colour ({job['hair_color']})")
    if job.get("texture"):
        keep.append(f"texture ({job['texture']})")
    keep_text = (" while keeping her hair " + " and ".join(keep) + " unchanged") if keep else ""
    return (
        f"Edit the attached headshot. Change ONLY her hairstyle from "
        f"\"{old_style}\" to \"{new_style}\"{keep_text}. "
        "Preserve the exact same person: same face, facial features, eyes, nose, "
        "mouth, brows, skin tone, skin marks and freckles; same expression, head "
        "pose, head-and-neck framing, lighting and fully transparent background "
        "(alpha channel). Do not change her age, race, build or anything else. "
        "Keep it a photorealistic professional media-day headshot with a "
        "head-and-neck crop and no clothing or shoulders in frame. "
        "Use transparent_background: true."
    )


def load_plan(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    jobs = data.get("jobs", data) if isinstance(data, dict) else data
    if isinstance(jobs, dict):
        jobs = [dict(v, id=k) for k, v in jobs.items()]
    out = []
    for job in jobs:
        job = dict(job)
        if "id" not in job:
            raise ValueError(f"plan job missing id: {job!r}")
        job.setdefault("source", job.get("source_path"))
        out.append(job)
    return out


def run_job(job: dict, args, out_dir: Path) -> dict:
    job_id = str(job["id"])
    dest = out_dir / f"{args.prefix}_{job_id}.png"
    prompt_file = out_dir / "prompts" / f"{args.prefix}_{job_id}.txt"
    prompt_file.parent.mkdir(parents=True, exist_ok=True)
    instruction = build_instruction(job)
    prompt_file.write_text(
        f"# Re-hair edit: {args.prefix}_{job_id}.png\n"
        f"- source: {job.get('source')}\n"
        f"- original bucket: {job.get('bucket', '?')}\n"
        f"- race: {job.get('race', '?')}\n"
        f"- old hairstyle: {job.get('old_style', '?')}\n"
        f"- new hairstyle: {job.get('new_style', '?')}\n"
        f"- texture/colour kept: {job.get('texture', '?')} / {job.get('hair_color', '?')}\n\n"
        + instruction + "\n",
        encoding="utf-8",
    )
    record = {
        "id": job_id,
        "name": dest.name,
        "source": str(job.get("source")),
        "bucket": job.get("bucket"),
        "race": job.get("race"),
        "old_style": job.get("old_style"),
        "new_style": job.get("new_style"),
        "texture": job.get("texture"),
        "hair_color": job.get("hair_color"),
        "prompt_file": str(prompt_file.relative_to(ROOT))
        if prompt_file.is_relative_to(ROOT) else str(prompt_file),
        "status": "pending",
    }
    if dest.exists():
        record["status"] = "skipped"
        return record

    source = Path(job.get("source") or "")
    if not source.is_absolute():
        source = ROOT / source
    if not source.exists():
        record["status"] = "failed"
        record["error"] = f"source image missing: {source}"
        return record
    if shutil.which("codex") is None:
        record["status"] = "failed"
        record["error"] = "codex not found"
        return record

    scratch = Path(tempfile.mkdtemp(prefix=f"mu-rehair-{job_id}-", dir="/tmp"))
    scaffold = EDIT_SCAFFOLD.format(instruction=instruction)
    prompt_path = scratch / "edit.md"
    prompt_path.write_text(scaffold, encoding="utf-8")
    last_path = scratch / "last.txt"

    cmd = [
        "codex", "exec", "--json", "--skip-git-repo-check",
        "-C", str(scratch),
        "-m", args.model,
        "-c", f'model_reasoning_effort="{args.effort}"',
        "-c", 'approval_policy="never"',
        "-c", 'sandbox_mode="read-only"',
        "--output-last-message", str(last_path),
        "-i", str(source),
        "-",
    ]
    started = time.time()
    try:
        with open(prompt_path, "r", encoding="utf-8") as stdin:
            proc = subprocess.run(cmd, stdin=stdin, capture_output=True,
                                  text=True, timeout=args.timeout)
    except subprocess.TimeoutExpired:
        record["status"] = "failed"
        record["error"] = f"timeout after {args.timeout}s"
        record["duration_s"] = round(time.time() - started, 1)
        return record
    except Exception as exc:  # noqa: BLE001
        record["status"] = "failed"
        record["error"] = str(exc)
        record["duration_s"] = round(time.time() - started, 1)
        return record

    record["duration_s"] = round(time.time() - started, 1)
    record["exit_code"] = proc.returncode

    thread_id = None
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except Exception:
            continue
        if event.get("type") == "thread.started":
            thread_id = event.get("thread_id")
            break
    if thread_id:
        record["thread_id"] = thread_id
        record["session_dir"] = str(generated_images_dir(thread_id))
        png = newest_png(generated_images_dir(thread_id), started)
        if png is not None:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(png, dest)
            record["source_png"] = str(png)
            record["bytes"] = dest.stat().st_size
            record["status"] = "done"
            return record

    last = last_path.read_text(encoding="utf-8").strip() if last_path.exists() else ""
    record["stderr_tail"] = proc.stderr[-400:] if proc.stderr else ""
    record["last_message"] = last[:500]
    record["status"] = "failed"
    lower = (proc.stderr or "").lower()
    if "moderation_blocked" in lower or "safety filter" in last.lower():
        record["error"] = "moderation_blocked"
    else:
        record["error"] = last or "no generated image found"
    return record


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--plan", required=True, help="re-hair plan JSON")
    ap.add_argument("--out", default=str(ROOT / "data" / "headshots" / "college_women"))
    ap.add_argument("--prefix", default="rehair", help="filename prefix for edited PNGs")
    ap.add_argument("--model", default="gpt-6.2-sol")
    ap.add_argument("--effort", default="low")
    ap.add_argument("--batch", type=int, default=10)
    ap.add_argument("--pause", type=float, default=0.0)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--retries", type=int, default=4)
    ap.add_argument("--only", default="", help="comma-separated job ids")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    jobs = load_plan(Path(args.plan))
    if args.only:
        wanted = {x.strip() for x in args.only.split(",") if x.strip()}
        jobs = [j for j in jobs if str(j["id"]) in wanted]
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "prompts").mkdir(exist_ok=True)
    manifest_path = out_dir / f"manifest_{args.prefix}.json"
    manifest = load_manifest(manifest_path)

    pending = []
    for job in jobs:
        dest = out_dir / f"{args.prefix}_{job['id']}.png"
        if dest.exists():
            manifest.setdefault("jobs", {})[str(job["id"])] = {
                **manifest.get("jobs", {}).get(str(job["id"]), {}),
                "id": str(job["id"]),
                "name": dest.name,
                "source": str(job.get("source")),
                "old_style": job.get("old_style"),
                "new_style": job.get("new_style"),
                "status": "done",
            }
            continue
        pending.append(job)
    save_manifest(manifest_path, manifest)
    print(f"{len(jobs)} selected, {len(pending)} pending, out={out_dir}", flush=True)
    if args.dry_run:
        for job in pending:
            print(f"  would edit {job['id']}: {job.get('old_style')} -> {job.get('new_style')}")
        return 0

    def one(job: dict) -> dict:
        rec = run_job(job, args, out_dir)
        attempt = 1
        while rec.get("status") == "failed" and attempt <= args.retries:
            attempt += 1
            print(f"  retry {job['id']} ({attempt - 1}/{args.retries}): "
                  f"{rec.get('error', '')[:80]}", flush=True)
            rec = run_job(job, args, out_dir)
            rec["attempts"] = attempt
        return rec

    print(f"--- {len(pending)} pending, {max(1, args.batch)} in flight", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.batch)) as pool:
        futures = {}
        for job in pending:
            if args.pause > 0 and futures:
                time.sleep(args.pause)
            futures[pool.submit(one, job)] = job
        for fut in concurrent.futures.as_completed(futures):
            job = futures[fut]
            try:
                rec = fut.result()
            except Exception as exc:  # noqa: BLE001
                rec = {"id": str(job["id"]), "status": "failed", "error": str(exc)}
            manifest.setdefault("jobs", {})[str(job["id"])] = rec
            save_manifest(manifest_path, manifest)
            print(f"  {rec.get('id')} {rec.get('status')} "
                  f"{rec.get('duration_s', '')}s {rec.get('error', '')}".rstrip(),
                  flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
