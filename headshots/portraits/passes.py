"""The portrait passes: age a face and swap its jersey, and record every pass (DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md
§2.7, §2.8, U6).

`run_passes(key)` runs one portrait through the ordered passes of the plan and leaves the result as the
folder's `portrait.png`:

1. **base** — invented (`source_kind="generated"`) faces only: the white-tee look of
   `docs/canonical_profiles/appearances/prompts/01_base.txt`. A real photo gets no base pass.
2. **age** — one edit per entry of `age_plan(age_delta(class_season, photo_year))`: the class's years past the
   photo's own year, split into edits of at most `AGE_CAP` years (`2034` against `2026` is two `4`-year edits).
   Aging runs once, at entry, by the accumulated delta; a 2026/2027 class needs none.
3. **swap** — the jersey/tee swap, the cheap last pass. The team's jersey when the manifest (or the caller)
   knows the team and its colours, else a plain white tee.

Each pass calls the generator with the previous pass's image as `ref_image` and its own prompt, writes the
result to `portrait.png` (atomically) as the next pass's input, and appends one entry to the manifest's
`passes` — `{"kind", "years"?, "route", "sha256"}` — alongside the run's `prompt_sha256` and `route`.

The bookkeeping is offline and deterministic: no network, no GPU, no seed. A failing pass leaves the
manifest exactly as it was (and the folder's previous `portrait.png` restored) and re-raises as a
`PortraitPassError` naming the pass. `dry_run=True` returns the plan and writes nothing at all.

    from headshots.portraits import passes
    passes.run_passes("pg4192", dry_run=True)                  # the plan, no files touched
    passes.run_passes("pg4192", route="agy")                   # every pass on the paid route
    passes.run_passes("pg4192", generate=fake, backend="browser")

`generate` is `headshots.local.generator.generate_headshot`'s interface —
`generate(prompt=..., ref_image=..., backend=..., config=...) -> PNG bytes` — and is injected so the tests
never load a model.
"""
from __future__ import annotations

import hashlib
import os
from typing import Any, Callable, Mapping

from headshots.portraits import prompts, store

#: The year a photo is assumed to have been taken (§2.6: the API carries no capture date), so the age delta of
#: a 2026 class is zero. `photo_year` in a manifest wins when the collector recorded it.
PHOTO_YEAR = 2026

#: The most years one age edit may add (§2.8): a bigger delta is split into several passes.
AGE_CAP = 4

#: The route each kind prefers, in order (§2.7). The runner uses the first; a caller's `route=` overrides all.
ROUTE_ORDER: dict[str, tuple[str, ...]] = {
    "base": ("browser", "openai"),
    "age": ("browser", "agy"),
    "swap": ("browser", "agy"),
}

#: Where the run starts and finishes in the portrait folder (§2.6).
NORMALIZED_NAME = "normalized.png"
PORTRAIT_NAME = "portrait.png"
SOURCE_GLOB = "source.*"

#: The source kinds a manifest may carry.
SOURCE_KINDS = ("photo", "generated")


class PortraitPassError(RuntimeError):
    """One pass of a portrait failed; the message names the pass and the key, and keeps the cause."""


# --- the plan -------------------------------------------------------------------------------------
def age_delta(class_season, photo_year: Any = PHOTO_YEAR) -> int:
    """The years to age a portrait by: `max(0, class_season - photo_year)` (§2.8).

    A class at or before the photo's year needs no aging, so a real photo of a 2026 or 2027 recruit is never
    touched (the ±2-year uncertainty of `photo_year` is accepted by design, D5).
    """
    try:
        return max(0, int(class_season) - int(photo_year))
    except (TypeError, ValueError):
        raise ValueError(f"age_delta: class_season {class_season!r} and photo_year {photo_year!r} are not "
                         "years") from None


def age_plan(delta, cap: int = AGE_CAP) -> list[int]:
    """A delta split into edits of at most `cap` years, largest first: `0 → []`, `2 → [2]`, `8 → [4, 4]`."""
    try:
        remaining = int(delta)
        cap = int(cap)
    except (TypeError, ValueError):
        raise ValueError(f"age_plan: delta {delta!r} and cap {cap!r} are not numbers") from None
    if cap < 1:
        raise ValueError(f"age_plan: cap {cap!r} would never make progress")
    if remaining <= 0:
        return []
    plan: list[int] = []
    while remaining > 0:
        step = min(cap, remaining)
        plan.append(step)
        remaining -= step
    return plan


def _plan(source_kind: str, delta: int) -> list[dict]:
    """The ordered passes for one portrait: the kinds, their years, and the route each prefers."""
    steps: list[dict] = []
    if source_kind == "generated":
        steps.append({"kind": "base"})
    for years in age_plan(delta):
        steps.append({"kind": "age", "years": years})
    steps.append({"kind": "swap"})
    for step in steps:
        step["route"] = ROUTE_ORDER[step["kind"]][0]
    return steps


def _run_route(route, step: dict) -> str:
    """A caller's `route=` wins for every pass; otherwise the kind's preferred route (§2.7)."""
    if route not in (None, ""):
        return str(route).strip().lower()
    return step["route"]


# --- the files ------------------------------------------------------------------------------------
def _stage_input(key: str, folder) -> bytes:
    """The image the first pass starts from: the canonical `normalized.png`, else the raw `source.*`."""
    normalized = folder / NORMALIZED_NAME
    if normalized.is_file():
        return normalized.read_bytes()
    sources = sorted(path for path in folder.glob(SOURCE_GLOB) if path.is_file())
    if sources:
        return sources[0].read_bytes()
    raise FileNotFoundError(f"run_passes: {key} has neither {NORMALIZED_NAME} nor a source image in {folder}")


def _write_atomic(path, data: bytes) -> None:
    """Write one image next to its target and replace it in one step, so no half a PNG is ever read."""
    temp = path.with_name(path.name + ".tmp")
    temp.write_bytes(data)
    os.replace(temp, path)


def _restore(path, previous: bytes | None) -> None:
    """Put the folder's previous `portrait.png` back (or remove the one this run created)."""
    if previous is None:
        if path.is_file():
            path.unlink()
        return
    _write_atomic(path, previous)


def _read_optional(path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _backend_config(manifest: Mapping[str, Any]):
    """A manifest's own backend config, when it carries one (`backend_config`, for the browser command)."""
    config = manifest.get("backend_config") if hasattr(manifest, "get") else None
    return dict(config) if isinstance(config, Mapping) else None


def _label(step: Mapping[str, Any]) -> str:
    """The pass as an error or a record names it: `age (2 years)`, `base`, `swap`."""
    if "years" in step:
        return f"{step['kind']} ({step['years']} year{'s' if step['years'] != 1 else ''})"
    return str(step["kind"])


# --- the runner -----------------------------------------------------------------------------------
def run_passes(key: str, *, backend=None, route=None, dry_run: bool = False,
               generate: Callable | None = None) -> dict:
    """Run one portrait's passes and record them in its manifest (§2.7, §2.8).

    Args:
        key: the portrait folder name (`store.key_for`).
        backend: a backend name or a `HeadshotBackend`, passed straight to the generator.
        route: a route name applied to every pass (`"browser"`, `"openai"`, `"agy"`); by default each kind
            takes the first route of `ROUTE_ORDER`.
        dry_run: build the plan and the prompts and return them; write no file and touch no manifest.
        generate: the generator to call, defaulting to `headshots.local.generator.generate_headshot`.

    Returns:
        The run's record: `key`, `source_kind`, `age_delta`, the `plan` (each step with its prompt and route),
        the recorded `passes`, the `prompt_sha256`, the manifest's `route`, and the manifest itself.

    Raises:
        PortraitPassError: a pass failed; the manifest is unchanged and the previous `portrait.png` restored.
        FileNotFoundError: the manifest, or the image a pass would start from, is missing.
        ValueError: the manifest has no `class_season`, or an unknown `source_kind`.
    """
    manifest = store.load(key)
    source_kind = str(manifest.get("source_kind") or "generated").strip().lower()
    if source_kind not in SOURCE_KINDS:
        raise ValueError(f"run_passes: {key} has source_kind {source_kind!r}; the kinds are {SOURCE_KINDS}")
    class_season = manifest.get("class_season")
    if class_season is None:
        raise ValueError(f"run_passes: {key} has no class_season, so its age delta is unknown")
    photo_year = manifest.get("photo_year")
    delta = age_delta(class_season, PHOTO_YEAR if photo_year is None else photo_year)

    team = prompts.manifest_team(manifest)
    colors = prompts.manifest_colors(manifest)
    plan = _plan(source_kind, delta)
    for step in plan:
        step["route"] = _run_route(route, step)
        step["prompt"] = prompts.build_pass_prompt(step["kind"], manifest, delta_years=step.get("years"),
                                                   team=team, colors=colors)
    digest = prompts.prompt_digest(step["prompt"] for step in plan)

    if dry_run:
        return {
            "key": key,
            "dry_run": True,
            "source_kind": source_kind,
            "age_delta": delta,
            "plan": plan,
            "passes": [],
            "prompt_sha256": digest,
            "route": plan[-1]["route"] if plan else None,
            "manifest": manifest,
        }

    if generate is None:
        from headshots.local.generator import generate_headshot as generate

    folder = store.portrait_dir(key)
    portrait_path = folder / PORTRAIT_NAME
    image = _stage_input(key, folder)
    previous_portrait = _read_optional(portrait_path)
    config = _backend_config(manifest)
    entries: list[dict] = []
    wrote = False
    try:
        for step in plan:
            try:
                result = generate(prompt=step["prompt"], ref_image=image, backend=backend, config=config)
            except Exception as exc:
                raise PortraitPassError(f"run_passes: {key} {_label(step)} pass failed: {exc}") from exc
            if not isinstance(result, (bytes, bytearray)) or not result:
                raise PortraitPassError(f"run_passes: {key} {_label(step)} pass returned no image bytes")
            data = bytes(result)
            _write_atomic(portrait_path, data)
            wrote = True
            image = data
            entry = {"kind": step["kind"]}
            if "years" in step:
                entry["years"] = step["years"]
            entry["route"] = step["route"]
            entry["sha256"] = hashlib.sha256(data).hexdigest()
            entries.append(entry)
    except BaseException:
        if wrote:                                   # the folder keeps the portrait it had before this run
            _restore(portrait_path, previous_portrait)
        raise

    manifest["passes"] = entries
    manifest["prompt_sha256"] = digest
    if entries:
        manifest["route"] = entries[-1]["route"]
    store.save(key, manifest)
    recorded = store.load(key)
    return {
        "key": key,
        "dry_run": False,
        "source_kind": source_kind,
        "age_delta": delta,
        "plan": plan,
        "passes": entries,
        "prompt_sha256": digest,
        "route": recorded.get("route"),
        "manifest": recorded,
        "portrait": str(portrait_path),
    }


__all__ = [
    "PHOTO_YEAR",
    "AGE_CAP",
    "ROUTE_ORDER",
    "NORMALIZED_NAME",
    "PORTRAIT_NAME",
    "SOURCE_KINDS",
    "PortraitPassError",
    "age_delta",
    "age_plan",
    "run_passes",
]
