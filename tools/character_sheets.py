"""Character appearance-sheet planner, verifier and recorder.

Read-only over ``docs/canonical_profiles/appearances`` (except ``record``).
The manifest schema, scopes, stage order and naming are in
``docs/canonical_profiles/appearances/README.md``.

Usage:
    python3 -m tools.character_sheets plan [--character SLUG] [--json]
    python3 -m tools.character_sheets status [--character SLUG] [--json]
    python3 -m tools.character_sheets verify [--character SLUG]
    python3 -m tools.character_sheets record --character SLUG --job JOB --run LABEL --model MODEL
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = Path(
    os.environ.get(
        "MU_APPEARANCES_ROOT", ROOT / "docs" / "canonical_profiles" / "appearances"
    )
)
PROMPTS = APP / "prompts"

TEAM_FOLDER = {
    "ULM": "ulm",
    "Oregon": "oregon",
    "OSU": "osu",
    "USC": "usc",
    "Panthers": "panthers",
}
REF_EXTS = ("png", "jpeg", "jpg", "webp")

# Provenance model per ingestion route (F4, 2026-12-16): ComfyUI is the primary local route;
# `nano-banana-3` is Antigravity subscription provenance and `codex-image` the Codex subscription
# route. Existing status.json entries are historical provenance and are never rewritten.
ROUTE_MODELS = {
    "comfyui": "local-comfyui-edit",
    "agy": "nano-banana-3",
    "codex": "codex-image",
}

# Stages whose masters carry an alpha channel (transparent background).
TRANSPARENT_STAGES = {
    "01_base.txt",
    "02_deage_face.txt",
    "03_age_face.txt",
    "04_physique.txt",
    "05_deage_body.txt",
    "06_nfl_portrait.txt",
    "07_uniform.txt",
    "08_college_portrait.txt",
}


def team_folder(name: str) -> str:
    return TEAM_FOLDER.get(name, str(name).strip().lower())


def read_manifest(path: Path) -> dict:
    manifest = json.loads(path.read_text())
    manifest["_dir"] = path.parent
    return manifest


def manifests(character: str | None = None) -> list[dict]:
    found = []
    for path in sorted((APP / "characters").glob("*/manifest.json")):
        manifest = read_manifest(path)
        if character and manifest.get("slug") != character:
            continue
        found.append(manifest)
    if not found:
        raise SystemExit(f"no manifest for {character or 'any character'} under {APP}")
    return found


def resolve_ref(team: str, kind: str) -> Path:
    folder = APP / "references" / "teams" / team_folder(team)
    for ext in REF_EXTS:
        candidate = folder / f"{kind}.{ext}"
        if candidate.exists():
            return candidate
    return folder / f"{kind}.<missing>"


def render_prompt(stage: str, target_age: int | None = None,
                  mapping: str | None = None, number: str | None = None) -> str:
    text = (PROMPTS / stage).read_text().strip()
    if target_age is not None:
        text = text.replace("{TARGET_AGE}", str(target_age))
    if number is not None:
        text = text.replace("{NUMBER}", str(number))
    if "{NUMBER}" in text:
        raise ValueError(f"{stage}: no jersey number provided")
    if mapping:
        text = text + "\n\n" + mapping
    return text


def jobs_for(manifest: dict) -> list[dict]:
    slug = manifest["slug"]
    folder = manifest["_dir"]
    ages = manifest["ages"]
    by_label = {age["label"]: age for age in ages}
    base_label = manifest.get("base_label", "20s")
    base_age = by_label[base_label]["age"]
    base_output = folder / "sheet" / f"{slug}_base_{base_label}.png"
    jobs: list[dict] = []

    def add(job_id, stage, inputs, output, target_age=None, mapping=None,
            number=None):
        jobs.append(
            {
                "id": f"{slug}/{job_id}",
                "stage": stage,
                "prompt_file": f"prompts/{stage}",
                "prompt": render_prompt(stage, target_age, mapping, number),
                "inputs": [str(p) for p in inputs],
                "output": str(output),
            }
        )

    base_input = folder / manifest["base"]
    add(f"base_{base_label}", "01_base.txt", [base_input], base_output)

    scope = manifest.get("scope", "principal")
    if scope == "portrait":
        return jobs

    for age in ages:
        label = age["label"]
        if label == base_label:
            continue
        stage = "02_deage_face.txt" if age["age"] < base_age else "03_age_face.txt"
        add(
            f"base_{label}",
            stage,
            [base_output],
            folder / "sheet" / f"{slug}_base_{label}.png",
            target_age=age["age"],
        )

    body_ref = folder / manifest["body_ref"]
    labels = set(by_label)

    def physique(label: str) -> None:
        add(
            f"full_body_{label}",
            "04_physique.txt",
            [folder / "sheet" / f"{slug}_base_{label}.png", body_ref],
            folder / "sheet" / f"{slug}_full_body_{label}.png",
        )

    body_labels: set[str] = set()
    if scope == "principal" and "20s" in labels:
        physique("20s")
        body_labels = {"20s"}
        if "10s" in labels:
            add(
                "full_body_10s",
                "05_deage_body.txt",
                [
                    folder / "sheet" / f"{slug}_full_body_20s.png",
                    folder / "sheet" / f"{slug}_base_10s.png",
                ],
                folder / "sheet" / f"{slug}_full_body_10s.png",
            )
            body_labels.add("10s")
    else:
        for label in by_label:
            physique(label)
            body_labels.add(label)

    if scope != "principal":
        return jobs

    jersey = folder / manifest["jersey"]
    for age in ages:
        label = age["label"]
        if age.get("nfl_team"):
            add(
                f"nfl_portrait_{label}",
                "06_nfl_portrait.txt",
                [folder / "sheet" / f"{slug}_base_{label}.png", jersey],
                folder / "sheet" / f"{slug}_nfl_portrait_{label}.png",
            )
        if age.get("college_team"):
            team = age["college_team"]
            add(
                f"college_portrait_{label}",
                "08_college_portrait.txt",
                [
                    folder / "sheet" / f"{slug}_base_{label}.png",
                    resolve_ref(team, "college"),
                ],
                folder / "sheet" / f"{slug}_college_portrait_{label}.png",
                mapping=f"Image 2 -> the {team} college uniform.",
            )
        if label not in body_labels:
            continue
        teams = []
        if age.get("college_team"):
            teams.append(age["college_team"])
        if age.get("nfl_team"):
            teams.append(age["nfl_team"])
        for team in teams:
            kind = "college" if team == age.get("college_team") else "nfl"
            for venue in ("home", "away"):
                add(
                    f"{team_folder(team)}_{venue}_uniform_base_{label}",
                    "07_uniform.txt",
                    [
                        folder / "sheet" / f"{slug}_full_body_{label}.png",
                        resolve_ref(team, venue),
                    ],
                    folder
                    / "sheet"
                    / f"{slug}_{team}_{venue.capitalize()}_uniform_base_{label}.png",
                    number=age.get(f"{kind}_number"),
                )
    return jobs


def job_state(job: dict) -> tuple[str, list[str]]:
    output = Path(job["output"])
    if output.exists():
        return "done", []
    missing = [p for p in job["inputs"] if not Path(p).exists()]
    return ("blocked" if missing else "ready"), missing


def cmd_plan(args) -> int:
    plan = []
    for manifest in manifests(args.character):
        for job in jobs_for(manifest):
            state, missing = job_state(job)
            plan.append({**job, "character": manifest["slug"], "state": state,
                         "missing": missing})
    if args.json:
        print(json.dumps(plan, indent=2))
        return 0
    for job in plan:
        line = f"{job['state']:<8} {job['id']:<42} -> {job['output']}"
        if job["missing"]:
            line += "  missing " + ", ".join(Path(p).name for p in job["missing"])
        print(line)
    counts = {s: sum(1 for j in plan if j["state"] == s) for s in ("done", "ready", "blocked")}
    print(f"\n{len(plan)} jobs: {counts['done']} done, {counts['ready']} ready, "
          f"{counts['blocked']} blocked")
    return 0


def cmd_status(args) -> int:
    rows = []
    for manifest in manifests(args.character):
        for job in jobs_for(manifest):
            state, _ = job_state(job)
            rows.append((manifest["slug"], job["id"].split("/", 1)[1], state))
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    print(f"{'character':<10} {'job':<42} state")
    for character, job_id, state in rows:
        print(f"{character:<10} {job_id:<42} {state}")
    return 0


def cmd_verify(args) -> int:
    bad = 0
    for manifest in manifests(args.character):
        for job in jobs_for(manifest):
            output = Path(job["output"])
            if not output.exists():
                continue
            data = output.read_bytes()[:8]
            if data != b"\x89PNG\r\n\x1a\n":
                print(f"BAD PNG   {output}")
                bad += 1
                continue
            if job["stage"] in TRANSPARENT_STAGES:
                try:
                    from PIL import Image
                except ImportError:
                    continue
                with Image.open(output) as image:
                    if image.mode not in ("RGBA", "LA"):
                        print(f"NO ALPHA  {output} (mode {image.mode})")
                        bad += 1
    print(f"{bad} problem(s)")
    return 1 if bad else 0


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def display_path(path: str) -> str:
    try:
        return str(Path(path).resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


def cmd_record(args) -> int:
    model = args.model or ROUTE_MODELS.get(args.run.strip().lower())
    if not model:
        known = ", ".join(sorted(ROUTE_MODELS))
        raise SystemExit(f"record needs --model for run {args.run!r} (known routes: {known})")
    manifest = manifests(args.character)[0]
    matches = [j for j in jobs_for(manifest) if j["id"] == f"{args.character}/{args.job}"]
    if not matches:
        raise SystemExit(f"no job {args.job!r} for {args.character}")
    job = matches[0]
    output = Path(job["output"])
    if not output.exists():
        raise SystemExit(f"output does not exist: {output}")
    status_path = manifest["_dir"] / "status.json"
    status = json.loads(status_path.read_text()) if status_path.exists() else {}
    status[args.job] = {
        "stage": job["stage"],
        "output": display_path(job["output"]),
        "output_sha256": sha256(output),
        "inputs": {display_path(p): sha256(Path(p)) for p in job["inputs"] if Path(p).exists()},
        "prompt_sha256": hashlib.sha256(job["prompt"].encode()).hexdigest(),
        "model": model,
        "run": args.run,
        "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    status_path.write_text(json.dumps(status, indent=2) + "\n")
    print(f"recorded {args.character}/{args.job}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    plan = sub.add_parser("plan", help="dependency-resolved jobs")
    plan.add_argument("--character")
    plan.add_argument("--json", action="store_true")
    plan.set_defaults(func=cmd_plan)

    status = sub.add_parser("status", help="done / ready / blocked per job")
    status.add_argument("--character")
    status.add_argument("--json", action="store_true")
    status.set_defaults(func=cmd_status)

    verify = sub.add_parser("verify", help="check masters exist and decode")
    verify.add_argument("--character")
    verify.set_defaults(func=cmd_verify)

    record = sub.add_parser("record", help="write a status.json provenance entry")
    record.add_argument("--character", required=True)
    record.add_argument("--job", required=True)
    record.add_argument("--run", required=True)
    record.add_argument("--model", default=None,
                        help="provenance model (default: from --run for comfyui/agy/codex; required otherwise)")
    record.set_defaults(func=cmd_record)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
