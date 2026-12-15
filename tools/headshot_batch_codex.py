#!/usr/bin/env python3
"""Run a batch of headshot prompts through offline `codex exec` subagents.

Each job is a new `codex exec` session in an empty scratch directory, told to
ignore the repo and call its built-in imagegen tool once with the prompt
verbatim. The agent model runs at `--effort low` (reasoning effort does not
choose the image model; it just launches the imagegen call). When the session
finishes the newest PNG in ``~/.codex/generated_images/<thread_id>/`` is copied
to the output folder as ``<prefix>_NN.png`` (prefix = `--name-prefix`, else the
prompt header's slug) and recorded in ``manifest_<prefix>.json``. The prompt is
saved as ``prompts/<prefix>_NN.txt`` so several rounds can share one folder.

Usage (a second round into the same folder as the first):
    python3 tools/headshot_batch_codex.py \
        --profiles college_women_profiles_2.json \
        --out data/headshots/college_women \
        --name-prefix baddie2 --batch 10 --pause 0

Resume-safe: existing destination PNGs are skipped. `--only 1,4,9` runs just
those indexes. Jobs run on a flat worker pool of `--batch` at a time (a slow
retrying job does not hold a whole wave).
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HEADER_RE = re.compile(r"^===== (.*?) =====\s*$", re.M)

SCAFFOLD = """You are an isolated image-generation worker. Do not read AGENTS.md, \
CLAUDE.md, PROJECT_SPEC.md, the agent board, or any repository file. Do not run \
git, list directories, edit files, search the web, or ask questions. Do not load \
any project instructions.

Your only task:
1. Use the built-in image generation tool (image_gen / imagegen) exactly once, \
not the CLI fallback script and not Python. Set transparent_background to true.
2. Pass the prompt between the markers below to the tool VERBATIM - do not \
rewrite, shorten, extend, translate, or add anything to it:

---PROMPT---
{prompt}
---END PROMPT---

3. If the tool succeeds, reply with exactly: DONE
4. If the tool fails or refuses, reply with exactly: FAILED: <short reason>
Do not generate a second image. Do not attempt to save or copy any file.
"""


def parse_profiles(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8")
    matches = list(HEADER_RE.finditer(text))
    jobs = []
    for i, match in enumerate(matches):
        header = match.group(1).strip()
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        parts = [p.strip() for p in header.split("·")]
        slug = parts[0] if parts else "job"
        number = i + 1
        m = re.match(r"(\d+)\s*/\s*(\d+)", parts[1]) if len(parts) > 1 else None
        if m:
            number = int(m.group(1))
        jobs.append({
            "index": number,
            "header": header,
            "slug": slug,
            "prompt": body,
        })
    return jobs


def load_manifest(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"jobs": {}}


def save_manifest(path: Path, manifest: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    tmp.replace(path)


def generated_images_dir(thread_id: str) -> Path:
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    return home / "generated_images" / thread_id


def newest_png(folder: Path, since: float) -> Path | None:
    if not folder.is_dir():
        return None
    pngs = [p for p in folder.glob("*.png") if p.stat().st_mtime >= since - 5]
    if not pngs:
        pngs = list(folder.glob("*.png"))
    if not pngs:
        return None
    return max(pngs, key=lambda p: p.stat().st_mtime)


def run_job(job: dict, args, out_dir: Path) -> dict:
    index = job["index"]
    prefix = getattr(args, "name_prefix", None) or job["slug"]
    name = f"{prefix}_{index:02d}.png"
    dest = out_dir / name
    prompt_file = out_dir / "prompts" / f"{prefix}_{index:02d}.txt"
    prompt_file.parent.mkdir(parents=True, exist_ok=True)
    prompt_file.write_text(job["prompt"] + "\n", encoding="utf-8")

    record = {
        "index": index,
        "name": name,
        "header": job["header"],
        "prompt_file": str(prompt_file.relative_to(ROOT)) if prompt_file.is_relative_to(ROOT) else str(prompt_file),
        "status": "pending",
    }
    if dest.exists():
        record["status"] = "skipped"
        return record

    if shutil.which("codex") is None:
        record["status"] = "failed"
        record["error"] = "codex not found"
        return record

    scratch = Path(tempfile.mkdtemp(prefix=f"mu-hs-{index:02d}-", dir="/tmp"))
    scaffold = SCAFFOLD.format(prompt=job["prompt"].strip())
    prompt_path = scratch / "prompt.md"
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

    duration = round(time.time() - started, 1)
    record["duration_s"] = duration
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
    record["stderr_tail"] = proc.stderr[-400:] if proc.stderr else ""

    # The subagent is told not to file-copy; take the newest PNG its session made.
    if thread_id:
        png = newest_png(generated_images_dir(thread_id), started)
        if png is not None:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(png, dest)
            record["source_png"] = str(png)
            record["bytes"] = dest.stat().st_size
            record["status"] = "done"
            return record

    # Fallback: the model may have copied to a path it printed in last.txt.
    last = last_path.read_text(encoding="utf-8").strip() if last_path.exists() else ""
    record["last_message"] = last[:500]
    record["status"] = "failed"
    reason = record.get("error")
    if not reason or reason == "no generated image found":
        lower = (proc.stderr or "").lower()
        if "moderation_blocked" in lower or "safety filter" in last.lower():
            reason = "moderation_blocked"
        else:
            reason = last or "no generated image found"
    record["error"] = reason
    return record


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profiles", default=str(ROOT / "college_women_profiles.json"))
    ap.add_argument("--out", default=str(ROOT / "data" / "headshots" / "college_women"))
    ap.add_argument("--model", default="gpt-6.2-sol")
    ap.add_argument("--effort", default="low",
                    help="reasoning effort of the launcher model (low / medium / high / xhigh / max)")
    ap.add_argument("--batch", type=int, default=10, help="jobs in flight at once")
    ap.add_argument("--pause", type=float, default=0.0,
                    help="seconds between job starts (default 0: no cooldown)")
    ap.add_argument("--name-prefix", default="",
                    help="filename prefix for PNGs/prompts in --out (default: the "
                         "prompt header's slug); use a new prefix when a second "
                         "round shares the folder")
    ap.add_argument("--manifest", default="",
                    help="manifest filename inside --out (default manifest_<prefix>.json)")
    ap.add_argument("--timeout", type=int, default=900, help="per-job timeout in seconds")
    ap.add_argument("--retries", type=int, default=2,
                    help="fresh-session attempts per job when a run fails or is blocked")
    ap.add_argument("--only", default="", help="comma-separated indexes to run, e.g. 1,4,9")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    jobs = parse_profiles(Path(args.profiles))
    if not jobs:
        print("no prompt blocks found", file=sys.stderr)
        return 2
    if args.only:
        wanted = {int(x) for x in args.only.split(",") if x.strip()}
        jobs = [j for j in jobs if j["index"] in wanted]

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "prompts").mkdir(exist_ok=True)
    prefix0 = args.name_prefix or jobs[0]["slug"]
    manifest_path = out_dir / (args.manifest or f"manifest_{prefix0}.json")
    manifest = load_manifest(manifest_path)
    if args.name_prefix:
        for job in jobs:
            job["slug"] = args.name_prefix

    pending = []
    for job in jobs:
        dest = out_dir / f"{job['slug']}_{job['index']:02d}.png"
        if dest.exists():
            manifest["jobs"][str(job["index"])] = {
                **manifest.get("jobs", {}).get(str(job["index"]), {}),
                "index": job["index"],
                "name": dest.name,
                "header": job["header"],
                "status": "done",
            }
            continue
        pending.append(job)
    save_manifest(manifest_path, manifest)

    print(f"{len(jobs)} selected, {len(pending)} pending, out={out_dir}", flush=True)
    if args.dry_run:
        for job in pending:
            print(f"  would run {job['index']:02d}: {job['header']}")
        return 0

    def one(job: dict) -> dict:
        rec = run_job(job, args, out_dir)
        attempt = 1
        while rec.get("status") == "failed" and attempt <= args.retries:
            attempt += 1
            print(f"  retry {rec.get('index'):02d} "
                  f"({attempt - 1}/{args.retries}): {rec.get('error', '')[:80]}",
                  flush=True)
            rec = run_job(job, args, out_dir)
            rec["attempts"] = attempt
        rec["index"] = job["index"]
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
                rec = {"index": job["index"], "status": "failed", "error": str(exc)}
            manifest.setdefault("jobs", {})[str(job["index"])] = rec
            save_manifest(manifest_path, manifest)
            print(f"  {rec.get('index'):02d} {rec.get('status')} "
                  f"{rec.get('duration_s', '')}s {rec.get('error', '')}".rstrip(),
                  flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
