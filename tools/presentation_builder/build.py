"""Unified presentation builder driver and offline Mu_Presentation.fbmod export (U4).

Implements OWNED_PRESENTATION_MOD_PLAN.md §2.3, §2.4, §2.5, and §5 U4:
- ``plan_build(specs, build_dir, staged_receipt=None, afc_ids=DEFAULT_AFC_IDS)``:
  builds the deterministic ordered harness step list over a fresh
  ``<build_dir>/mu_presentation.fbproject`` (res-clone for all 50 fonts with
  ``--register-font --in --in-sha256`` -> ebx-clone -> ebx-set -> texture-clone ->
  import-texture -> widget ebx-clone -> ebx-rewire -> approved flow/media
  import-res/import-cas -> hud-conference-route -> ebx-dump --project ->
  export-mod). Build 1B includes the 49 approved in-place primetime movie/flow
  specs across 25 owner paths (24 movie EBX + 24 movie chunks + prg_sizzle_flow_p;
  D35 allow-list = 17 original-identity + 25 media paths = 42 exact paths); only
  unapproved in-place media specs would be recorded in ``known_media_gaps`` (none
  after Build 1B), and ``out_of_scope_media_gaps`` lists the explicit retained-source
  residuals. The default plan has zero ``manual_or_deferred_step`` entries, and any
  injected deferred step still makes the build partial (M1).
- ``verify_exported_fbmod(...)``: parses the exported ``.fbmod`` via
  ``tools.fbmod_inspect.parse_fbmod`` and enforces ``FMENC001`` encryption on
  every non-empty payload, required bundle presence (``1513049150``,
  ``1904190826``), zero unnamespaced replacements of conflicting shared textures
  or timeout flows, optional game-build / fingerprint header matching, and the
  expected in-place media EBX/flow RES names plus 24 movie chunk GUIDs (audit-cp
  M-6160 F6).
- ``build_acceptance_markdown(receipt)``: emits the Seat-1 PC acceptance brief
  reusing §2.5 of ``OWNED_PRESENTATION_MOD_PLAN.md``.
- ``run_build(...)``: drives validation, ``MmcHarness info`` preflight, staging,
  fresh-project assembly, export, header + preflight verification, and receipt /
  acceptance emission (or a pure ``dry_run=True`` plan with no disk/harness I/O).
  Only after validation, `info` and staging pass does it move an existing mod and
  its sibling receipt as a pair to `.previous` (rotating earlier `.previous` pairs
  to numbered suffixes), so a refused early build never sidelines a good mod.
- ``install_brief(...)``: refuses ``Mu Base`` unconditionally; in dry mode emits
  the Seat-1 ``CLAIM · Madden PC (Seat 1)`` install command + acceptance brief
  without touching ``Mods/`` or ``manager_config.json``; with ``apply=True``
  refuses a missing/corrupt/non-complete sibling receipt or a `fbmod_sha256`
  mismatch and delegates to ``tools.mod_builder.install.install``.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shlex
import struct
from typing import Any, Callable, Sequence

from tools import fbmod_inspect
from tools.mod_builder import harness as mod_harness
from tools.mod_builder import install as mod_install

from . import preflight
from .manifest import (
    CONFLICTING_SHARED_TEXTURES,
    CONFLICTING_TIMEOUT_FLOWS,
    IN_PLACE_MEDIA_OWNER_PATHS,
    NETWORK_CHANNEL_ASSET,
    NETWORK_CHANNEL_VALUES,
    NIGHT_CHANNEL_RAW_VALUES,
    ORIGINAL_IDENTITY_OVERWRITES,
    U1R_AFC_TEAM_IDS,
    U1R_BANNER_CHOOSER,
    U1R_CBS_BANNER_CASES,
    U1R_CBS_BANNER_CLONES,
    U1R_CBS_BANNER_OFFSETS,
    U1R_COMPACT_CLONES,
    U1R_CONSUMER_CLONES,
    U1R_EXACT_PATH_OVERWRITES,
    U1R_ROUTING_GAPS,
    U1R_SCOREBUG_CLONES,
    U1R_VANILLA_FALLBACK,
    U1R_WATERMARK_CLONES,
    AssetSpec,
    allow_list_paths,
    exact_path_overwrites,
    generate_default_manifest,
    in_place_media_export_requirements,
    in_place_media_overwrites,
    is_in_place_media_spec,
    known_media_gaps,
    load_manifest,
    original_identity_overwrites,
    out_of_scope_media_gaps,
    routing_clone_inventory,
    routing_summary,
    source_summary,
    spec_deferred_reason,
    template_mapping_summary,
    validate_manifest,
)
from .stage import (
    default_assets_root,
    sha256_file,
    stage_assets,
    staged_payload_suffix,
)

DEFAULT_BUILD_DIR = Path("data/mod_builds/mu_presentation")
DEFAULT_AFC_IDS = "2,3,4,5,8,9,10,12,17,18,22,23,25,29,30,32"
DEFAULT_AFC_HUD_ASSET = "mu/presentation/cbs/ScoreHud_MH_CBS"

SCOREHUD_WRAPPER_ASSET = "UI/Screen/InGame/ScoreHud/ScoreHudWrapper"
SCOREHUD_MH_VANILLA = "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh"
RIMEFONTCONFIG_ASSET = "global/rime/rimefontconfig"

REQUIRED_BUNDLES: tuple[int, ...] = (1513049150, 1904190826)

# D35: the exact, enumerated set of original EA paths this build may write, handed to
# MmcHarness with `--allow-original-file`. It is the manifest's 17 identity_mode ==
# "original_identity" destinations plus the exact in-place media owner paths required by
# import-res/import-cas (flow RES, movie EBX/chunk owners); both sets are recorded in
# qa.csv (42 rows). A change to the list is a change to the manifest and shows up in the
# run's allow-list file.
ALLOW_LIST_FILENAME = "original_identity_allow_list.txt"
QA_CSV_FILENAME = "qa.csv"
QA_CSV_HEADER = ("spec", "kind", "file", "original_path", "status")
DEFERRED_STATUS = "deferred"
OVERWRITE_WRITTEN = "written"

MOD_TITLE = "Mu Presentation"
MOD_AUTHOR = "JR (Project Mu)"
MOD_VERSION = "1.0"
MOD_CATEGORY = "Presentation"
MOD_DESCRIPTION = (
    "Project Mu owned 5-network NFL presentation package "
    "(CBS/FOX/TNF/SNF/MNF scorebugs, fonts, watermarks, banners, quarter cards)."
)

_ROOT_SCOREHUD_SOURCES: frozenset[str] = frozenset(
    {
        "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh",
        "ui/screen/ingame/scorehud/eatheme/customhud/thursdaynight/scorehud_tn",
        "ui/screen/ingame/scorehud/eatheme/customhud/sundaynight/scorehud_sn",
        "ui/screen/ingame/scorehud/eatheme/customhud/mondaynight/scorehud_mn",
    }
)
_CONFLICTING_TEXTURES_SET = frozenset(CONFLICTING_SHARED_TEXTURES)
_CONFLICTING_TIMEOUT_SET = frozenset(CONFLICTING_TIMEOUT_FLOWS)
# Zero-pointer P1b rewire children U1R removes instead of passing --allow-none: their
# owned clones have no consumer pointer on 3495249 (explicit gap rows name each one).
_U1R_EXCLUDED_AUTO_REWIRE_TARGETS = frozenset(
    {
        "mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_playclock_mh_cbs",
        "mu/presentation/cbs/ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_timeout_widget_mh_cbs",
        "mu/presentation/snf/branding/snplogo_sn",
        "mu/presentation/mnf/branding/scorehud_mn_mnp_140",
        "mu/presentation/mnf/branding/scorehud_mn_mnp_glow_140",
    }
)
# Explicit U1R consumer rewires (all expected to replace > 0 pointers; no --allow-none).
_U1R_EXPLICIT_REWIRES: tuple[tuple[str, str, str, str, str, str], ...] = (
    (
        "mu/presentation/snf/consumers/scorehud_gameinfo_sn",
        "content/ui/widgets/scorehud/sundaynight/snplogo_sn",
        "mu/presentation/snf/branding/snplogo_sn",
        "snf.consumer.scorehud_gameinfo_sn",
        "snf",
        "Rewire cloned SNF GameInfo consumer to the owned snplogo_sn texture",
    ),
    (
        "mu/presentation/snf/consumers/endofquarterbanner_sn",
        "content/ui/widgets/scorehud/sundaynight/snplogo_sn",
        "mu/presentation/snf/branding/snplogo_sn",
        "snf.consumer.endofquarterbanner_sn",
        "snf",
        "Rewire cloned SNF EndOfQuarterBanner consumer to the owned snplogo_sn texture",
    ),
    (
        "mu/presentation/snf/scorebug/scorehud_sn",
        "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/SundayNight/ScoreHud_GameInfo_SN",
        "mu/presentation/snf/consumers/scorehud_gameinfo_sn",
        "snf.scorebug.scorehud_sn",
        "snf",
        "Repoint SNF scorebug root to the cloned ScoreHud_GameInfo_SN consumer",
    ),
    (
        "mu/presentation/mnf/consumers/scorehud_mn_mnp",
        "ui/screen/ingame/scorehud/eatheme/customhud/mondaynight/texture/scorehud_mn_mnp_140",
        "mu/presentation/mnf/branding/scorehud_mn_mnp_140",
        "mnf.consumer.scorehud_mn_mnp",
        "mnf",
        "Rewire cloned MNF ScoreHud_MN_MNP consumer to the owned mnp_140 texture",
    ),
    (
        "mu/presentation/mnf/consumers/scorehud_mn_mnp_glow",
        "ui/screen/ingame/scorehud/eatheme/customhud/mondaynight/texture/scorehud_mn_mnp_glow_140",
        "mu/presentation/mnf/branding/scorehud_mn_mnp_glow_140",
        "mnf.consumer.scorehud_mn_mnp_glow",
        "mnf",
        "Rewire cloned MNF ScoreHud_MN_MNP_Glow consumer to the owned mnp_glow_140 texture",
    ),
    (
        "mu/presentation/mnf/scorebug/scorehud_mn",
        "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MondayNight/Texture/ScoreHud_MN_MNP",
        "mu/presentation/mnf/consumers/scorehud_mn_mnp",
        "mnf.scorebug.scorehud_mn",
        "mnf",
        "Repoint MNF scorebug root to the cloned ScoreHud_MN_MNP consumer",
    ),
    (
        "mu/presentation/mnf/scorebug/scorehud_mn",
        "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MondayNight/Texture/ScoreHud_MN_MNP_Glow",
        "mu/presentation/mnf/consumers/scorehud_mn_mnp_glow",
        "mnf.scorebug.scorehud_mn",
        "mnf",
        "Repoint MNF scorebug root to the cloned ScoreHud_MN_MNP_Glow consumer",
    ),
)
_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")


class BuildError(RuntimeError):
    """Raised when presentation build planning or execution fails."""


class BuildVerificationError(BuildError):
    """Raised when exported .fbmod or preflight verification fails."""

    def __init__(self, message: str, *, errors: list[str] | None = None) -> None:
        super().__init__(message)
        self.errors: list[str] = list(errors or [message])


def _norm(path: str) -> str:
    return path.strip().lower()


def _safe_filename(name: str) -> str:
    return _SAFE_SLUG_RE.sub("_", name.replace("/", "__")).strip("_") or "asset"


def _validate_afc_ids(afc_ids: str) -> str:
    if not isinstance(afc_ids, str) or not afc_ids.strip():
        raise BuildError("afc_ids must be a non-empty comma-separated list of team presentation IDs")
    parts = [p.strip() for p in afc_ids.split(",") if p.strip()]
    parsed: list[int] = []
    for part in parts:
        try:
            val = int(part)
        except ValueError as exc:
            raise BuildError(f"invalid team ID {part!r} in afc_ids={afc_ids!r}") from exc
        if not (1 <= val <= 32):
            raise BuildError(f"team ID {val} out of range 1..32 in afc_ids={afc_ids!r}")
        parsed.append(val)
    if len(parsed) != 16 or len(set(parsed)) != 16:
        raise BuildError(
            f"afc_ids must contain exactly 16 unique IDs in 1..32, got {len(parsed)} ({len(set(parsed))} unique)"
        )
    return ",".join(str(v) for v in parsed)


def allow_list_path(build_dir: str | Path) -> Path:
    """Path of the D35 enumerated allow-list handed to MmcHarness for this build."""
    return Path(build_dir) / "work" / ALLOW_LIST_FILENAME


def write_original_identity_allow_list(
    specs: Sequence[AssetSpec], build_dir: str | Path
) -> tuple[Path, list[dict[str, str]]]:
    """Write D35's enumerated allow-list and return it with the 17 original-identity rows.

    One exact path per line, sorted, with a comment header naming D35. The file holds the
    manifest's declared original-identity destinations plus any JR-approved exact in-place
    media owner paths — no prefix, no wildcard — so the harness can permit exactly those
    writes and refuse everything else. The returned rows are the 17
    ``identity_mode == "original_identity"`` rows; the 25 Build 1B in-place media owner
    paths are enumerated separately by ``in_place_media_overwrites`` and both sets are
    recorded in ``qa.csv`` (42 rows).
    """
    rows = original_identity_overwrites(specs)
    path = allow_list_path(build_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    # allow_list_paths unions the 17 D35 original-identity rows, the 25 Build 1B in-place
    # media owner paths and the M-6194 exact paths Build 1 / U1R actually uses (3 by
    # default, 45 paths total), all exact names with no wildcard/prefix.
    lines = [
        "# D35 enumerated original-identity allow-list for MmcHarness"
        " (--allow-original-file).",
        "# One exact path per line; generated from the manifest's identity_mode =="
        ' "original_identity" specs plus any approved in-place media destinations.',
        "# The harness refuses every other write outside mu/presentation/ or mu/research/.",
    ]
    lines.extend(allow_list_paths(specs))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path, rows


def _qa_step_reports_overwrite(step: dict[str, Any]) -> bool:
    result = step.get("result") if isinstance(step.get("result"), dict) else {}
    return (
        step.get("status") == "ok"
        and isinstance(result, dict)
        and bool(result.get("original_identity_overwrite"))
    )


def _qa_step_media_kind(step: dict[str, Any]) -> str:
    verb = str(step.get("verb") or "")
    if verb == "import-res":
        return "flow"
    if verb == "import-cas":
        command = step.get("command") if isinstance(step.get("command"), list) else []
        if "--kind" in command:
            idx = command.index("--kind")
            if idx + 1 < len(command):
                return str(command[idx + 1]).strip().lower()
        return "chunk" if "#chunk:" in str(step.get("dest_asset") or "").lower() else "ebx"
    return ""


def write_qa_csv(
    rows: Sequence[dict[str, str]],
    executed_steps: Sequence[dict[str, Any]],
    build_dir: str | Path,
) -> Path:
    """Record each approved overwrite (17 original-identity + 25 in-place media) in ``qa.csv``.

    That record is what replaced the old "never touch EA files" guarantee (D35): every
    overwrite is auditable after the fact, next to the step that made it. Build 1B's 25
    in-place media owner paths must be recorded here too (audit-cp M-6160 F3): 42 rows,
    each ``written`` only when its harness step(s) reported ``original_identity_overwrite``.
    A movie row needs both its EBX and its chunk step to report the overwrite (not just
    either one); the 17 original-identity rows keep their existing flag behaviour.
    """
    written_paths: set[str] = set()
    for step in executed_steps:
        result = step.get("result") if isinstance(step.get("result"), dict) else {}
        if step.get("status") != "ok" or not isinstance(result, dict):
            continue
        for key in ("destination", "dest_res", "afc_variant"):
            value = result.get(key)
            if (
                result.get("original_identity_overwrite")
                and isinstance(value, str)
                and value.strip()
            ):
                written_paths.add(value.strip().lower())
        exact_written = result.get("exact_path_overwrites")
        if isinstance(exact_written, list):
            for path in exact_written:
                if isinstance(path, str) and path.strip():
                    written_paths.add(path.strip().lower())
    write_verbs = {
        "res-clone",
        "texture-clone",
        "ebx-clone",
        "import-texture",
        "hud-conference-route",
        "presentation-network-route",
        "banner-route",
        "import-res",
        "import-cas",
    }
    steps_by_target: dict[str, list[dict[str, Any]]] = {}
    for step in executed_steps:
        if str(step.get("verb") or "") not in write_verbs:
            continue
        targets: set[str] = set()
        dest = step.get("dest_asset")
        if isinstance(dest, str) and dest.strip():
            targets.add(dest.split("#chunk:", 1)[0].strip().lower())
        result = step.get("result") if isinstance(step.get("result"), dict) else {}
        if isinstance(result, dict):
            for key in ("destination", "dest_res", "afc_variant"):
                value = result.get(key)
                if isinstance(value, str) and value.strip():
                    targets.add(value.split("#chunk:", 1)[0].strip().lower())
        for target in targets:
            steps_by_target.setdefault(target, []).append(step)

    def _media_row_written(row: dict[str, str], file_norm: str) -> bool:
        relevant = steps_by_target.get(file_norm, [])
        if not relevant:
            return False
        if not all(_qa_step_reports_overwrite(step) for step in relevant):
            return False
        if row.get("kind") == "ebx_edit":
            kinds = {_qa_step_media_kind(step) for step in relevant}
            return "ebx" in kinds and "chunk" in kinds
        if row.get("kind") == "flow_res":
            return any(_qa_step_media_kind(step) == "flow" for step in relevant)
        return True

    path = Path(build_dir) / QA_CSV_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [",".join(QA_CSV_HEADER)]
    for row in rows:
        file_norm = row["file"].strip().lower()
        if file_norm in {p.strip().lower() for p in U1R_EXACT_PATH_OVERWRITES}:
            # M-6194 exact-path rows (wrapper, rimefontconfig, banner chooser) are written
            # by presentation-network-route / res-clone --register-font / banner-route and
            # reported through each step's exact_path_overwrites list.
            written = file_norm in written_paths
        elif row.get("kind") in ("ebx_edit", "flow_res"):
            written = _media_row_written(row, file_norm)
        else:
            written = file_norm in written_paths
        status = OVERWRITE_WRITTEN if written else DEFERRED_STATUS
        lines.append(
            ",".join(
                (
                    row["spec"],
                    row["kind"],
                    row["file"].strip(),
                    row["original_path"].strip(),
                    status,
                )
            )
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _resolve_afc_hud_asset(
    specs: Sequence[AssetSpec],
    explicit_afc_hud: str | None = None,
) -> str:
    """Resolve and verify the cloned AFC ScoreHud_MH target present in ``specs``."""
    cloned_dests = {
        _norm(s.dest_asset): s.dest_asset
        for s in specs
        if s.kind == "ebx_clone" and s.dest_asset.strip()
    }
    if explicit_afc_hud is not None:
        key = _norm(explicit_afc_hud)
        if key not in cloned_dests:
            raise BuildError(
                f"required AFC HUD asset {explicit_afc_hud!r} is missing from manifest specs"
            )
        return cloned_dests[key]

    # Prefer canonical mu/presentation/cbs/ScoreHud_MH_CBS when present in specs.
    canonical_key = _norm(DEFAULT_AFC_HUD_ASSET)
    if canonical_key in cloned_dests:
        return cloned_dests[canonical_key]

    # Fall back to the CBS ebx_clone of vanilla ScoreHud_MH in generate_default_manifest().
    for spec in specs:
        if (
            spec.network == "cbs"
            and spec.asset_class == "scorebug"
            and spec.kind == "ebx_clone"
            and _norm(spec.source_vanilla) == SCOREHUD_MH_VANILLA
            and _norm(spec.dest_asset).startswith("mu/presentation/")
        ):
            return spec.dest_asset

    raise BuildError(
        f"manifest is missing cloned AFC ScoreHud_MH asset: expected {DEFAULT_AFC_HUD_ASSET!r} "
        f"(or a CBS ebx_clone of {SCOREHUD_MH_VANILLA!r})"
    )


def _resolve_staged_path(
    spec: AssetSpec,
    build_path: Path,
    staged_by_key: dict[str, str],
) -> Path:
    if spec.key in staged_by_key:
        return Path(staged_by_key[spec.key])
    if spec.swap_override:
        return Path(spec.swap_override)
    suffix = staged_payload_suffix(
        spec, Path(spec.payload_rel).suffix if spec.payload_rel else ".bin"
    )
    safe_key = _SAFE_SLUG_RE.sub("_", spec.key).strip("_") or "asset"
    return build_path / "work" / "staged" / spec.network / spec.asset_class / f"{safe_key}{suffix}"


def _match_font_for_style(
    style_spec: AssetSpec,
    fonts_by_network: dict[str, list[AssetSpec]],
) -> str | None:
    explicit = style_spec.metadata.get("font_asset_path")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()

    net_fonts = fonts_by_network.get(style_spec.network, [])
    if not net_fonts:
        return None

    style_stem = style_spec.dest_asset.rsplit("/", 1)[-1].lower()
    prefix = style_stem.split("_", 1)[0]
    for font in net_fonts:
        font_stem = font.dest_asset.rsplit("/", 1)[-1].lower()
        if font_stem == prefix or font_stem.startswith(prefix + "_"):
            return font.dest_asset

    # Vanilla Nordt font styles keep their vanilla FontAssetPath unless overridden.
    if style_stem.startswith("nordt"):
        return None
    if len(net_fonts) == 1:
        return net_fonts[0].dest_asset
    return None


def _step(
    *,
    phase: str,
    verb: str,
    command: list[str],
    reason: str,
    asset_key: str | None = None,
    dest_asset: str | None = None,
    network: str | None = None,
    kind: str = "harness",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "phase": phase,
        "kind": kind,
        "verb": verb,
        "command": list(command),
        "asset_key": asset_key,
        "dest_asset": dest_asset,
        "network": network,
        "reason": reason,
    }
    if extra:
        out.update(extra)
    return out


def _spec_res_type_hex(spec: AssetSpec) -> str:
    """Return the manifest ``metadata['res_type']`` as MmcHarness's ``0xXXXXXXXX`` text."""
    raw = spec.metadata.get("res_type")
    if raw is None:
        raise BuildError(
            f"spec {spec.key!r} ({spec.kind}) requires metadata['res_type'] for import-res"
        )
    if isinstance(raw, str):
        text = raw.strip()
        try:
            value = int(text, 16) if text.lower().startswith("0x") else int(text, 0)
        except ValueError as exc:
            raise BuildError(f"spec {spec.key!r} has invalid metadata res_type {raw!r}") from exc
    elif isinstance(raw, int) and not isinstance(raw, bool):
        value = raw
    else:
        raise BuildError(f"spec {spec.key!r} has invalid metadata res_type {raw!r}")
    if not (0 < value <= 0xFFFFFFFF):
        raise BuildError(f"spec {spec.key!r} metadata res_type {raw!r} is not a 32-bit code")
    return f"0x{value:08X}"


def _chunk_guid_for_spec(spec: AssetSpec) -> str:
    """Return the chunk GUID a movie_chunk spec targets (``#chunk:<guid>`` or metadata)."""
    dest = spec.dest_asset.strip()
    marker = dest.lower().find("#chunk:")
    suffix = dest[marker + len("#chunk:") :].strip() if marker >= 0 else ""
    metadata_guid = str(spec.metadata.get("chunk_guid") or "").strip()
    if suffix and metadata_guid and suffix.lower() != metadata_guid.lower():
        raise BuildError(
            f"movie_chunk spec {spec.key!r} dest chunk GUID {suffix!r} does not match "
            f"metadata chunk_guid {metadata_guid!r}"
        )
    guid = suffix or metadata_guid
    if not guid:
        raise BuildError(
            f"movie_chunk spec {spec.key!r} needs a #chunk:<guid> destination or metadata chunk_guid"
        )
    return guid


def _validate_staged_receipt(
    specs: Sequence[AssetSpec],
    entries_by_key: dict[str, dict[str, Any]],
) -> None:
    """Validate staged receipt hashes against the manifest pins before planning imports.

    ``stage.py`` already verifies baseline payload SHA-256s while copying; the build
    re-checks the receipt and the staged bytes so an edited/overridden staged file can never
    be handed to import-res/import-cas under a manifest digest it no longer matches.
    """
    for spec in specs:
        entry = entries_by_key.get(spec.key)
        if entry is None:
            continue
        source = str(entry.get("source") or "")
        recorded_raw = entry.get("sha256")
        recorded = str(recorded_raw).strip().lower() if recorded_raw else ""
        manifest_sha = (
            spec.payload_sha256.strip().lower()
            if isinstance(spec.payload_sha256, str) and spec.payload_sha256.strip()
            else ""
        )
        if source == "baseline" and manifest_sha and recorded and recorded != manifest_sha:
            raise BuildError(
                f"staged payload SHA-256 mismatch for {spec.key!r}: manifest {manifest_sha}"
                f" != staged receipt {recorded}"
            )
        staged_path = entry.get("staged_path")
        if not staged_path:
            continue
        staged_file = Path(str(staged_path))
        if source in ("baseline", "override", "owned_generated"):
            if not staged_file.is_file():
                raise BuildError(
                    f"staged payload file missing for {spec.key!r}: {staged_file}"
                )
            actual = sha256_file(staged_file).lower()
            recorded_staged_raw = entry.get("staged_sha256")
            recorded_staged = (
                str(recorded_staged_raw).strip().lower()
                if recorded_staged_raw
                else recorded
            )
            if recorded_staged and actual != recorded_staged:
                raise BuildError(
                    f"staged payload on disk does not match its staging receipt for "
                    f"{spec.key!r}: receipt {recorded_staged} != disk {actual}"
                )
            if source == "baseline" and manifest_sha and not entry.get("converted"):
                if actual != manifest_sha:
                    raise BuildError(
                        f"staged payload SHA-256 mismatch for {spec.key!r}: expected {manifest_sha}"
                        f" != disk {actual}"
                    )
            if source == "override" and recorded_staged and actual != recorded_staged:
                raise BuildError(
                    f"staged override payload mismatch for {spec.key!r}: expected "
                    f"{recorded_staged} != disk {actual}"
                )
            if source == "owned_generated":
                owned = spec.metadata.get("owned_replacement") or {}
                pin = str(owned.get("asset_sha256") or "").strip().lower()
                if pin and actual != pin:
                    raise BuildError(
                        f"owned generated texture SHA-256 mismatch for {spec.key!r}: "
                        f"manifest {pin} != disk {actual}"
                    )


def _staged_step_extra(
    spec: AssetSpec,
    staged_path: Path,
    entries_by_key: dict[str, dict[str, Any]],
    **extra_fields: Any,
) -> dict[str, Any]:
    entry = entries_by_key.get(spec.key) or {}
    recorded = entry.get("sha256")
    staged_recorded = entry.get("staged_sha256") or recorded
    out: dict[str, Any] = {
        "staged_path": str(staged_path),
        "payload_sha256": spec.payload_sha256 or None,
        "staged_sha256": str(staged_recorded).strip().lower() if staged_recorded else None,
    }
    if entry.get("converted"):
        out["converted_payload"] = True
        out["conversion"] = dict(entry.get("conversion") or {})
    if entry.get("owned_generated"):
        out["owned_generated"] = True
        out["conversion"] = dict(entry.get("conversion") or {})
    out.update(extra_fields)
    return out


def plan_build(
    specs: Sequence[AssetSpec],
    build_dir: str | Path,
    staged_receipt: dict[str, Any] | None = None,
    afc_ids: str = DEFAULT_AFC_IDS,
    *,
    afc_hud_asset: str | None = None,
    allow_list_file: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Produce the deterministic ordered build plan over a fresh ``.fbproject``.

    Ordering:
        (a) ``res-clone`` for every ``font_ttf`` row (``--zero-meta --register-font
            --in <staged TTF> --in-sha256 <digest>``), including the 5 D35
            original-identity Font RES rows
        (b) ``ebx-clone`` + ``ebx-set`` (``FontLookup[0].FontAssetPath``) for ``font_style``
        (c) ``texture-clone`` + ``import-texture`` for ``texture_clone`` and
            ``import-texture`` for ``texture_import``
        (d) ``ebx-clone`` for cloned HUD/watermark/quarter_card/banner/ticker
            widgets + ``ebx-rewire`` where needed
        (e) ``import-res`` for ``flow_res`` and ``import-cas`` (``--kind ebx`` /
            ``--kind chunk``) for raw in-place media specs, consuming staged payloads
        (f) ``hud-conference-route`` on ``UI/Screen/InGame/ScoreHud/ScoreHudWrapper``
            pointing ``afc_ids`` to the verified CBS ``ScoreHud_MH`` clone
        (g) ``ebx-dump --project`` readback verification for routed consumers
        (h) ``export-mod`` to ``<build_dir>/mu_presentation.fbmod``
    """
    errors = validate_manifest(specs)
    if errors:
        raise BuildError(
            f"Manifest validation failed ({len(errors)} error(s)): " + "; ".join(errors[:5])
        )

    normalized_afc_ids = _validate_afc_ids(afc_ids)
    deferred_entries: list[tuple[AssetSpec, str]] = []
    active_specs: list[AssetSpec] = []
    for spec in specs:
        reason = spec_deferred_reason(spec)
        if reason is not None:
            deferred_entries.append((spec, reason))
        else:
            active_specs.append(spec)
    resolved_afc_hud = _resolve_afc_hud_asset(active_specs, explicit_afc_hud=afc_hud_asset)

    build_path = Path(build_dir)
    project_path = build_path / "mu_presentation.fbproject"
    fbmod_path = build_path / "mu_presentation.fbmod"
    readback_dir = build_path / "work" / "readback"
    # D35 + Build 1B: every write-capable harness step names the exact enumerated allow-list,
    # so the harness permits the 17 original-identity destinations plus the 25 approved
    # in-place media owner paths and refuses anything else.
    allow_flag = ["--allow-original-file", str(allow_list_file or allow_list_path(build_path))]

    staged_by_key: dict[str, str] = {}
    staged_entries_by_key: dict[str, dict[str, Any]] = {}
    if staged_receipt and isinstance(staged_receipt.get("entries"), list):
        for entry in staged_receipt["entries"]:
            if not isinstance(entry, dict) or not entry.get("key"):
                continue
            key = str(entry["key"])
            if entry.get("staged_path"):
                staged_by_key[key] = str(entry["staged_path"])
            staged_entries_by_key[key] = entry
    if staged_entries_by_key:
        _validate_staged_receipt(specs, staged_entries_by_key)

    steps: list[dict[str, Any]] = []

    font_ttf_specs = [
        s for s in active_specs if s.asset_class == "font_ttf" and s.kind == "res_clone"
    ]
    font_style_specs = [
        s for s in active_specs if s.asset_class == "font_style" and s.kind == "ebx_clone"
    ]
    texture_clone_specs = [s for s in active_specs if s.kind == "texture_clone"]
    texture_import_specs = [s for s in active_specs if s.kind == "texture_import"]
    widget_clone_specs = [
        s
        for s in active_specs
        if s.kind == "ebx_clone" and s.asset_class != "font_style"
    ]

    fonts_by_network: dict[str, list[AssetSpec]] = {}
    for font_spec in font_ttf_specs:
        fonts_by_network.setdefault(font_spec.network, []).append(font_spec)

    # (a) res-clone for every font_ttf row: it clones the RimeTtfAsset EBX + Font RES,
    # registers the clone in rimefontconfig (--register-font), and carries the staged TTF bytes
    # (--in/--in-sha256) instead of the template asset's payload. The 5 original-identity rows
    # keep the same full chain at their D35 destination paths (audit-cp F1).
    for spec in font_ttf_specs:
        staged_path = _resolve_staged_path(spec, build_path, staged_by_key)
        cmd = [
            "res-clone",
            str(project_path),
            spec.source_vanilla,
            spec.dest_asset,
            "--zero-meta",
            "--register-font",
        ]
        if spec.res_name:
            cmd.extend(["--res", spec.res_name])
        if spec.bundles:
            cmd.extend(["--bundle", ",".join(spec.bundles)])
        cmd.extend(["--in", str(staged_path)])
        if spec.payload_sha256:
            cmd.extend(["--in-sha256", spec.payload_sha256])
        cmd.extend(allow_flag)
        steps.append(
            _step(
                phase="font_ttf",
                verb="res-clone",
                command=cmd,
                asset_key=spec.key,
                dest_asset=spec.dest_asset,
                network=spec.network,
                reason=f"Clone Font RES + RimeTtfAsset ({spec.font_family or spec.dest_asset}), carry staged TTF bytes, and register in rimefontconfig",
                extra=_staged_step_extra(spec, staged_path, staged_entries_by_key),
            )
        )

    # (b) ebx-clone + ebx-set (FontLookup[0].FontAssetPath) for font_style
    for spec in font_style_specs:
        steps.append(
            _step(
                phase="font_style",
                verb="ebx-clone",
                command=["ebx-clone", str(project_path), spec.source_vanilla, spec.dest_asset, *allow_flag],
                asset_key=spec.key,
                dest_asset=spec.dest_asset,
                network=spec.network,
                reason=f"Clone RimeFontStyle {spec.dest_asset}",
            )
        )
    for spec in font_style_specs:
        target_font = _match_font_for_style(spec, fonts_by_network)
        if target_font is not None:
            steps.append(
                _step(
                    phase="font_style",
                    verb="ebx-set",
                    command=[
                        "ebx-set",
                        str(project_path),
                        spec.dest_asset,
                        "FontLookup[0].FontAssetPath",
                        target_font,
                    ],
                    asset_key=spec.key,
                    dest_asset=spec.dest_asset,
                    network=spec.network,
                    reason=f"Point {spec.dest_asset} FontLookup[0].FontAssetPath to {target_font}",
                )
            )

    # (c) texture-clone + import-texture for texture_clone, and a texture-clone template step
    # before import-texture for texture_import (the asset must exist under an owned prefix first).
    texture_template_specs = [*texture_clone_specs, *texture_import_specs]
    for spec in texture_template_specs:
        cmd = ["texture-clone", str(project_path), spec.source_vanilla, spec.dest_asset]
        if spec.res_name:
            cmd.extend(["--res", spec.res_name])
        if spec.bundles:
            cmd.extend(["--bundle", ",".join(spec.bundles)])
        cmd.extend(allow_flag)
        if spec.kind == "texture_import":
            reason = (
                f"Clone vanilla TextureAsset template {spec.source_vanilla} to owned "
                f"{spec.dest_asset} so import-texture has an existing destination asset"
            )
        else:
            reason = f"Clone TextureAsset + RES + chunk to {spec.dest_asset}"
        steps.append(
            _step(
                phase="texture",
                verb="texture-clone",
                command=cmd,
                asset_key=spec.key,
                dest_asset=spec.dest_asset,
                network=spec.network,
                reason=reason,
            )
        )
    for spec in texture_clone_specs:
        staged_path = _resolve_staged_path(spec, build_path, staged_by_key)
        steps.append(
            _step(
                phase="texture",
                verb="import-texture",
                command=[
                    "import-texture",
                    str(project_path),
                    spec.dest_asset,
                    str(staged_path),
                    *allow_flag,
                ],
                asset_key=spec.key,
                dest_asset=spec.dest_asset,
                network=spec.network,
                reason=f"Import staged pixels into cloned texture {spec.dest_asset}",
                extra=_staged_step_extra(spec, staged_path, staged_entries_by_key),
            )
        )
    for spec in texture_import_specs:
        staged_path = _resolve_staged_path(spec, build_path, staged_by_key)
        steps.append(
            _step(
                phase="texture",
                verb="import-texture",
                command=[
                    "import-texture",
                    str(project_path),
                    spec.dest_asset,
                    str(staged_path),
                    *allow_flag,
                ],
                asset_key=spec.key,
                dest_asset=spec.dest_asset,
                network=spec.network,
                reason=f"Import staged pixels into texture {spec.dest_asset}",
                extra=_staged_step_extra(spec, staged_path, staged_entries_by_key),
            )
        )

    # (d) ebx-clone for cloned HUD/watermark/quarter_card/banner/ticker widgets + ebx-rewire
    for spec in widget_clone_specs:
        steps.append(
            _step(
                phase="widget_clone",
                verb="ebx-clone",
                command=["ebx-clone", str(project_path), spec.source_vanilla, spec.dest_asset, *allow_flag],
                asset_key=spec.key,
                dest_asset=spec.dest_asset,
                network=spec.network,
                reason=f"Clone {spec.asset_class} widget {spec.dest_asset}",
            )
        )

    # U1R CBS banner offsets (r5/cbs_banner_layouts/verify_cbs_banner_layouts.py):
    # Object.Layers[0].Elements[0].VerticalLayout OffsetStart/OffsetEnd per clone.
    for spec in active_specs:
        dest = spec.dest_asset.strip()
        offsets = U1R_CBS_BANNER_OFFSETS.get(dest)
        if offsets is None:
            # Match case-insensitively but preserve the manifest's dest case.
            for offset_dest, pair in U1R_CBS_BANNER_OFFSETS.items():
                if _norm(offset_dest) == _norm(dest):
                    offsets = pair
                    break
        if offsets is None:
            continue
        offset_start, offset_end = offsets
        for field, value in (("OffsetStart", offset_start), ("OffsetEnd", offset_end)):
            path = f"Object.Layers[0].Elements[0].VerticalLayout.{field}"
            steps.append(
                _step(
                    phase="banner_offset",
                    verb="ebx-set",
                    command=["ebx-set", str(project_path), dest, path, str(value)],
                    asset_key=spec.key,
                    dest_asset=dest,
                    network=spec.network,
                    reason=(
                        f"Apply CBS banner offset {field}={value} on {dest} "
                        f"(OffsetStart={offset_start}, OffsetEnd={offset_end})"
                    ),
                    extra={
                        "widget": dest,
                        "offset_field": field,
                        "value": value,
                        "offset_start": offset_start,
                        "offset_end": offset_end,
                    },
                )
            )

    rewire_seen: set[tuple[str, str, str]] = set()

    def _add_rewire(
        consumer: str,
        from_asset: str,
        to_asset: str,
        *,
        asset_key: str,
        network: str,
        allow_none: bool = False,
        reason: str,
    ) -> None:
        sig = (_norm(consumer), _norm(from_asset), _norm(to_asset))
        if sig in rewire_seen or _norm(from_asset) == _norm(to_asset):
            return
        rewire_seen.add(sig)
        cmd = ["ebx-rewire", str(project_path), consumer, from_asset, to_asset]
        if allow_none:
            cmd.append("--allow-none")
        steps.append(
            _step(
                phase="rewire",
                verb="ebx-rewire",
                command=cmd,
                asset_key=asset_key,
                dest_asset=consumer,
                network=network,
                reason=reason,
            )
        )

    # Explicit metadata["rewire"] directives on any widget spec.
    for spec in widget_clone_specs:
        raw_rewires = spec.metadata.get("rewire")
        if isinstance(raw_rewires, list):
            for item in raw_rewires:
                if isinstance(item, dict) and item.get("from") and item.get("to"):
                    _add_rewire(
                        spec.dest_asset,
                        str(item["from"]),
                        str(item["to"]),
                        asset_key=spec.key,
                        network=spec.network,
                        allow_none=False,
                        reason=f"Rewire {spec.dest_asset} from {item['from']} to {item['to']}",
                    )
                elif isinstance(item, (list, tuple)) and len(item) == 2:
                    _add_rewire(
                        spec.dest_asset,
                        str(item[0]),
                        str(item[1]),
                        asset_key=spec.key,
                        network=spec.network,
                        allow_none=False,
                        reason=f"Rewire {spec.dest_asset} from {item[0]} to {item[1]}",
                    )

    # Automatic same-network rewiring for watermark widgets -> watermark textures, and
    # root ScoreHud widgets -> cloned child scorebug widgets & textures.
    routed_consumers: list[str] = [SCOREHUD_WRAPPER_ASSET, resolved_afc_hud]
    active_dest_by_norm = {
        _norm(spec.dest_asset): spec.dest_asset
        for spec in active_specs
        if isinstance(spec.dest_asset, str) and spec.dest_asset.strip()
    }
    # U1R readback targets: the banner chooser, every CBS banner clone (offset readback),
    # the four cloned consumers and the published shared network channel.
    u1r_readback_targets: list[str] = []
    if _norm(U1R_BANNER_CHOOSER) in active_dest_by_norm:
        u1r_readback_targets.append(active_dest_by_norm[_norm(U1R_BANNER_CHOOSER)])
        u1r_readback_targets.insert(0, NETWORK_CHANNEL_ASSET)
    for dest in (*U1R_CBS_BANNER_CLONES, *U1R_CONSUMER_CLONES.values()):
        actual = active_dest_by_norm.get(_norm(dest))
        if actual:
            u1r_readback_targets.append(actual)
    for target in u1r_readback_targets:
        if target not in routed_consumers:
            routed_consumers.append(target)
    for spec in widget_clone_specs:
        if spec.asset_class == "watermark":
            routed_consumers.append(spec.dest_asset)
            wm_textures = [
                t
                for t in (*texture_clone_specs, *texture_import_specs)
                if t.network == spec.network
                and t.asset_class == "watermark"
                and _norm(t.source_vanilla) != _norm(t.dest_asset)
            ]
            for tex in wm_textures:
                _add_rewire(
                    spec.dest_asset,
                    tex.source_vanilla,
                    tex.dest_asset,
                    asset_key=spec.key,
                    network=spec.network,
                    allow_none=False,
                    reason=f"Rewire watermark widget {spec.dest_asset} to cloned watermark {tex.dest_asset}",
                )
        elif spec.asset_class == "scorebug" and (
            _norm(spec.source_vanilla) in _ROOT_SCOREHUD_SOURCES
            or _norm(spec.dest_asset) == _norm(resolved_afc_hud)
        ):
            routed_consumers.append(spec.dest_asset)
            # D52: owned replacements are authored recipes, not source-name substitutions into
            # the vanilla root graph; do not auto-rewire them into the root (PC evidence/authoring
            # is recorded in metadata['owned_replacement']).
            child_widgets = [
                w
                for w in widget_clone_specs
                if w.network == spec.network
                and w.asset_class == "scorebug"
                and w.source_origin != "owned"
                and _norm(w.dest_asset) != _norm(spec.dest_asset)
                and _norm(w.source_vanilla) != _norm(w.dest_asset)
            ]
            for child in child_widgets:
                if _norm(child.dest_asset) in _U1R_EXCLUDED_AUTO_REWIRE_TARGETS:
                    continue
                _add_rewire(
                    spec.dest_asset,
                    child.source_vanilla,
                    child.dest_asset,
                    asset_key=spec.key,
                    network=spec.network,
                    allow_none=False,
                    reason=f"Rewire {spec.dest_asset} child widget {child.source_vanilla} -> {child.dest_asset}",
                )
            hud_textures = [
                t
                for t in (*texture_clone_specs, *texture_import_specs)
                if t.network == spec.network
                and t.asset_class == "scorebug"
                and t.source_origin != "owned"
                and _norm(t.source_vanilla) != _norm(t.dest_asset)
            ]
            for tex in hud_textures:
                if _norm(tex.dest_asset) in _U1R_EXCLUDED_AUTO_REWIRE_TARGETS:
                    continue
                _add_rewire(
                    spec.dest_asset,
                    tex.source_vanilla,
                    tex.dest_asset,
                    asset_key=spec.key,
                    network=spec.network,
                    allow_none=False,
                    reason=f"Rewire {spec.dest_asset} texture {tex.source_vanilla} -> {tex.dest_asset}",
                )

    # U1R explicit consumer rewires (SNF snplogo via cloned GameInfo/EOQ consumers; MNF
    # mnp_140/glow via cloned ScoreHud_MN_MNP/Glow consumers; owned roots repointed to
    # those owned consumers). Every expected rewire must replace pointers > 0: no
    # --allow-none is emitted anywhere in the plan.
    active_dest_index = {_norm(spec.dest_asset): spec for spec in active_specs if spec.dest_asset}
    for consumer, from_asset, to_asset, asset_key, network, reason in _U1R_EXPLICIT_REWIRES:
        if _norm(consumer) not in active_dest_index or _norm(to_asset) not in active_dest_index:
            continue
        _add_rewire(
            consumer,
            from_asset,
            to_asset,
            asset_key=asset_key,
            network=network,
            allow_none=False,
            reason=reason,
        )

    # (e) import-res for flow_res, import-cas for raw media ebx_edit / movie_chunk specs.
    # Deterministic manifest order; every write carries the enumerated allow-list flag.
    flow_specs = [s for s in active_specs if s.kind == "flow_res"]
    for spec in flow_specs:
        staged_path = _resolve_staged_path(spec, build_path, staged_by_key)
        res_type_hex = _spec_res_type_hex(spec)
        cmd = [
            "import-res",
            str(project_path),
            spec.dest_asset,
            "--in",
            str(staged_path),
            "--res-type",
            res_type_hex,
        ]
        if spec.bundles:
            cmd.extend(["--bundle", ",".join(spec.bundles)])
        cmd.extend(allow_flag)
        steps.append(
            _step(
                phase="flow_import",
                verb="import-res",
                command=cmd,
                asset_key=spec.key,
                dest_asset=spec.dest_asset,
                network=spec.network,
                reason=(
                    f"Import staged PresentationFlow RES payload into {spec.dest_asset} "
                    f"(res_type {res_type_hex})"
                ),
                extra=_staged_step_extra(
                    spec,
                    staged_path,
                    staged_entries_by_key,
                    res_type=res_type_hex,
                ),
            )
        )

    for spec in active_specs:
        if not is_in_place_media_spec(spec) or spec.kind == "flow_res":
            continue
        staged_path = _resolve_staged_path(spec, build_path, staged_by_key)
        if spec.kind == "movie_chunk":
            chunk_guid = _chunk_guid_for_spec(spec)
            cmd = [
                "import-cas",
                str(project_path),
                spec.dest_asset,
                "--in",
                str(staged_path),
                "--kind",
                "chunk",
            ]
            if "#chunk:" not in spec.dest_asset.lower():
                cmd.extend(["--chunk-guid", chunk_guid])
            if spec.bundles:
                cmd.extend(["--bundle", ",".join(spec.bundles)])
            cmd.extend(allow_flag)
            steps.append(
                _step(
                    phase="media_import",
                    verb="import-cas",
                    command=cmd,
                    asset_key=spec.key,
                    dest_asset=spec.dest_asset,
                    network=spec.network,
                    reason=(
                        f"Import staged movie chunk CAS record into {spec.dest_asset} "
                        f"(--kind chunk)"
                    ),
                    extra=_staged_step_extra(
                        spec,
                        staged_path,
                        staged_entries_by_key,
                        chunk_guid=chunk_guid,
                    ),
                )
            )
        elif spec.kind == "ebx_edit":
            cmd = [
                "import-cas",
                str(project_path),
                spec.dest_asset,
                "--in",
                str(staged_path),
                "--kind",
                "ebx",
            ]
            if spec.bundles:
                cmd.extend(["--bundle", ",".join(spec.bundles)])
            cmd.extend(allow_flag)
            steps.append(
                _step(
                    phase="media_import",
                    verb="import-cas",
                    command=cmd,
                    asset_key=spec.key,
                    dest_asset=spec.dest_asset,
                    network=spec.network,
                    reason=(
                        f"Import staged movie EBX CAS record into in-place asset "
                        f"{spec.dest_asset} (--kind ebx)"
                    ),
                    extra=_staged_step_extra(spec, staged_path, staged_entries_by_key),
                )
            )
        else:
            raise BuildError(
                f"unexpected in-place media spec kind {spec.kind!r} for {spec.key!r}"
            )

    # (f) U1R: one presentation-network-route step makes every ScoreHudWrapper edit at once
    # from the native 25/86/130 shape, publishes mu/presentation/shared/network-channel and
    # routes CBS/FOX/TNF/SNF/MNF scorebugs + CBS/FOX watermarks while preserving the vanilla
    # ScoreHud_MH / NetworkBugWatermarkBannerWidget_MH fallback. The v0.25 night channel
    # (93/185/277 -> TNF/SNF/MNF) is checked before away conference (AFC -> CBS, NFC -> FOX,
    # unknown -> stock). U2/U3 read the channel and never edit the wrapper.
    # L1 (audit-helium 14a97bc): the default manifest must fail closed if any of the seven
    # U1R clone destinations is missing instead of silently routing it to the CBS scorebug.
    # A synthetic mini manifest that declares none of the canonical U1R clone destinations
    # keeps the explicit resolved-AFC fallback for back-compat.
    _u1r_clone_dests = tuple(U1R_SCOREBUG_CLONES.values()) + tuple(U1R_WATERMARK_CLONES.values())
    _u1r_clone_strict = any(_norm(dest) in active_dest_by_norm for dest in _u1r_clone_dests)

    def _pick_clone_asset(dest_path: str, fallback: str) -> str:
        found = active_dest_by_norm.get(_norm(dest_path))
        if found:
            return found
        if _u1r_clone_strict:
            raise BuildError(
                f"U1R routing clone missing from manifest: {dest_path} (refusing to fall back "
                f"to {fallback})"
            )
        return fallback

    cbs_hud_asset = _pick_clone_asset(U1R_SCOREBUG_CLONES["cbs"], resolved_afc_hud)
    fox_hud_asset = _pick_clone_asset(U1R_SCOREBUG_CLONES["fox"], resolved_afc_hud)
    tnf_hud_asset = _pick_clone_asset(U1R_SCOREBUG_CLONES["tnf"], resolved_afc_hud)
    snf_hud_asset = _pick_clone_asset(U1R_SCOREBUG_CLONES["snf"], resolved_afc_hud)
    mnf_hud_asset = _pick_clone_asset(U1R_SCOREBUG_CLONES["mnf"], resolved_afc_hud)
    cbs_wm_asset = _pick_clone_asset(U1R_WATERMARK_CLONES["cbs"], resolved_afc_hud)
    fox_wm_asset = _pick_clone_asset(U1R_WATERMARK_CLONES["fox"], resolved_afc_hud)
    steps.append(
        _step(
            phase="network_route",
            verb="presentation-network-route",
            command=[
                "presentation-network-route",
                str(project_path),
                NETWORK_CHANNEL_ASSET,
                cbs_hud_asset,
                fox_hud_asset,
                tnf_hud_asset,
                snf_hud_asset,
                mnf_hud_asset,
                cbs_wm_asset,
                fox_wm_asset,
                normalized_afc_ids,
                *allow_flag,
            ],
            asset_key="shared.scorehud_wrapper",
            dest_asset=SCOREHUD_WRAPPER_ASSET,
            network="shared",
            reason=(
                f"U1R one-step {SCOREHUD_WRAPPER_ASSET} network router (native 25/86/130 shape): "
                f"night channel first then away conference, publish {NETWORK_CHANNEL_ASSET} via "
                f"channelWriter, route CBS/FOX/TNF/SNF/MNF scorebugs + ordinary night slots, keep "
                f"vanilla fallback (CBS/FOX watermark clones recorded as explicit routing gaps)"
            ),
            extra={
                "channel": NETWORK_CHANNEL_ASSET,
                "channel_values": dict(NETWORK_CHANNEL_VALUES),
                "night_channel_raw_values": dict(NIGHT_CHANNEL_RAW_VALUES),
                "afc_ids": normalized_afc_ids,
                "afc_hud_asset": cbs_hud_asset,
                "scorebug_clones": {
                    "cbs": cbs_hud_asset,
                    "fox": fox_hud_asset,
                    "tnf": tnf_hud_asset,
                    "snf": snf_hud_asset,
                    "mnf": mnf_hud_asset,
                },
                "watermark_clones": {"cbs": cbs_wm_asset, "fox": fox_wm_asset},
                "watermark_routing": {
                    "routed": False,
                    "gap_ids": [
                        "cbs_watermark_scorehudwrapper_unrouted",
                        "fox_watermark_scorehudwrapper_unrouted",
                    ],
                },
                "scorebug_ordinary_slots": [
                    "ScoreHudThursdayNightFootball",
                    "ScoreHudSundayNightFootball",
                    "ScoreHudMondayNightFootball",
                ],
                "vanilla_fallback": dict(U1R_VANILLA_FALLBACK),
                "holiday_night_precedence": "night_channel_first_then_away_conference",
                "exact_path_overwrites": [SCOREHUD_WRAPPER_ASSET],
            },
        )
    )

    # Banner chooser route: 4 CBS banner clones (6 banner enum cases), SNF/TNF compact
    # widgets and the cloned SNF EndOfQuarterBanner consumer. Conditional on the chooser or
    # a routing clone being present so small synthetic manifests keep their compact plan.
    banner_route_relevant = (
        _norm(U1R_BANNER_CHOOSER) in active_dest_by_norm
        or any(_norm(dest) in active_dest_by_norm for dest in U1R_CBS_BANNER_CLONES)
        or any(_norm(dest) in active_dest_by_norm for dest in U1R_COMPACT_CLONES.values())
    )
    if banner_route_relevant:
        cbs_banner_clones = [
            active_dest_by_norm[_norm(dest)]
            for dest in U1R_CBS_BANNER_CLONES
            if _norm(dest) in active_dest_by_norm
        ]
        compact_pairs: list[str] = []
        for spec in active_specs:
            key = spec.key
            if key in {
                "snf.compact.gamescoresmallbannerwidget_sn",
                "snf.compact.playerbannerwidget_sn",
                "tnf.compact.gamescoresmallbannerwidget_tn",
                "snf.consumer.endofquarterbanner_sn",
            }:
                compact_pairs.append(f"{spec.source_vanilla}={spec.dest_asset}")
        steps.append(
            _step(
                phase="banner_route",
                verb="banner-route",
                command=[
                    "banner-route",
                    str(project_path),
                    NETWORK_CHANNEL_ASSET,
                    U1R_BANNER_CHOOSER,
                    ",".join(cbs_banner_clones),
                    ",".join(compact_pairs),
                    *allow_flag,
                ],
                asset_key="shared.rimebannerwidgetchooser",
                dest_asset=U1R_BANNER_CHOOSER,
                network="shared",
                reason=(
                    "U1R banner chooser route: 4 CBS banner layout clones via channel 1 (6 banner enum "
                    "cases: GenericNFLNameplate/MVP/PlayerCoachBanner/Player Record Broken); SNF/TNF "
                    "compact and EndOfQuarterBanner clones recorded as explicit unrouted gaps"
                ),
                extra={
                    "channel": NETWORK_CHANNEL_ASSET,
                    "chooser": U1R_BANNER_CHOOSER,
                    "cbs_banner_clones": cbs_banner_clones,
                    "banner_cases": dict(U1R_CBS_BANNER_CASES),
                    "compact_pairs": compact_pairs,
                    "compact_routing": {
                        "routed": False,
                        "gap_ids": [
                            "snf_compact_gamescoresmallbanner_chooser_unrouted",
                            "snf_compact_playerbanner_chooser_unrouted",
                            "tnf_compact_gamescoresmallbanner_chooser_unrouted",
                        ],
                    },
                    "reserved_compact_clones": dict(U1R_COMPACT_CLONES),
                    "exact_path_overwrites": [U1R_BANNER_CHOOSER],
                },
            )
        )

    # (f) ebx-dump --project readback verification for routed consumers
    seen_consumers: set[str] = set()
    for consumer in routed_consumers:
        c_norm = _norm(consumer)
        if c_norm in seen_consumers:
            continue
        seen_consumers.add(c_norm)
        dump_out = readback_dir / f"{_safe_filename(consumer)}.json"
        steps.append(
            _step(
                phase="readback",
                verb="ebx-dump",
                command=[
                    "ebx-dump",
                    consumer,
                    str(dump_out),
                    "--project",
                    str(project_path),
                ],
                asset_key=None,
                dest_asset=consumer,
                network="shared" if c_norm == _norm(SCOREHUD_WRAPPER_ASSET) else None,
                reason=f"Read back routed consumer {consumer} from project before export",
                extra={"out_path": str(dump_out)},
            )
        )

    # Explicit deferred gaps (e.g. recovered baseline assets with no vanilla source, or texture
    # payloads that cannot be converted offline). They are recorded as steps so a partial plan is
    # honest and never claims `complete` while a real gap remains; run_build skips them.
    for spec, reason in deferred_entries:
        extra: dict[str, Any] = {
            "spec_kind": spec.kind,
            "source_origin": spec.source_origin,
        }
        if spec.source_recovered is not None:
            extra["source_recovered"] = spec.source_recovered
        if spec.payload_rel:
            extra["payload_rel"] = spec.payload_rel
        steps.append(
            _step(
                phase="deferred",
                kind="manual_or_deferred_step",
                verb="deferred",
                command=[],
                asset_key=spec.key,
                dest_asset=spec.dest_asset,
                network=spec.network,
                reason=reason,
                extra=extra,
            )
        )

    # (g) export-mod <project> <build_dir>/mu_presentation.fbmod ...
    steps.append(
        _step(
            phase="export",
            verb="export-mod",
            command=[
                "export-mod",
                str(project_path),
                str(fbmod_path),
                "--title",
                MOD_TITLE,
                "--author",
                MOD_AUTHOR,
                "--version",
                MOD_VERSION,
                "--category",
                MOD_CATEGORY,
                "--description",
                MOD_DESCRIPTION,
            ],
            asset_key=None,
            dest_asset=str(fbmod_path),
            network="shared",
            reason=f"Export encrypted FMENC001 presentation package to {fbmod_path}",
        )
    )

    return steps


def verify_exported_fbmod(
    fbmod_path: str | Path,
    expected_game_build: int | None = None,
    expected_fingerprint: str | None = None,
    required_bundles: Sequence[int] | None = REQUIRED_BUNDLES,
    expected_media: dict[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """Verify an exported ``.fbmod`` via ``tools.fbmod_inspect.parse_fbmod``.

    Checks:
    - All non-empty payloads start with ``FMENC001`` (``payload_magic``).
    - Every ID in ``required_bundles`` is present across resources.
    - Zero unnamespaced replacements of ``CONFLICTING_SHARED_TEXTURES`` or
      ``CONFLICTING_TIMEOUT_FLOWS``.
    - Header ``game_version`` / ``header_hash`` match ``expected_game_build`` /
      ``expected_fingerprint`` when supplied.
    - When ``expected_media`` is supplied (``{"ebx": [...], "res": [...],
      "chunks": [...]}`` from ``manifest.in_place_media_export_requirements``), every
      expected movie EBX owner, flow RES name and movie chunk GUID is present with the
      matching resource type (audit-cp M-6160 F6).

    Raises ``BuildVerificationError`` if any check fails.
    """
    path = Path(fbmod_path)
    if not path.is_file():
        raise BuildVerificationError(f"exported .fbmod not found: {path}")

    try:
        mod = fbmod_inspect.parse_fbmod(path)
    except (OSError, ValueError, struct.error, IndexError) as exc:
        raise BuildVerificationError(f"failed to parse .fbmod '{path}': {exc}") from exc

    resources = mod.get("resources") or []
    errors: list[str] = []
    unencrypted: list[str] = []
    conflicting: list[str] = []
    bundle_counts: Counter[int] = Counter()
    type_counts: Counter[str] = Counter()
    non_empty_payloads = 0
    encrypted_payloads = 0

    for res in resources:
        rtype = str(res.get("type") or "")
        type_counts[rtype] += 1
        for bid in res.get("bundles") or []:
            bundle_counts[int(bid)] += 1

        if res.get("index", -1) >= 0 and int(res.get("data_size") or 0) > 0:
            non_empty_payloads += 1
            if res.get("payload_magic") == fbmod_inspect.ENCRYPTED_MAGIC:
                encrypted_payloads += 1
            else:
                unencrypted.append(str(res.get("name") or f"index:{res.get('index')}"))

        if rtype not in ("embedded", "bundle"):
            name_norm = _norm(str(res.get("name") or ""))
            if name_norm in _CONFLICTING_TEXTURES_SET or name_norm in _CONFLICTING_TIMEOUT_SET:
                conflicting.append(str(res.get("name") or ""))

    if unencrypted:
        errors.append(
            f"unencrypted payload(s) missing FMENC001 magic ({len(unencrypted)}): "
            + ", ".join(unencrypted[:5])
        )

    req_list = [int(b) for b in (required_bundles or ())]
    missing_bundles = [b for b in req_list if b not in bundle_counts]
    if missing_bundles:
        errors.append(
            f"missing required bundle ID(s) {missing_bundles} (found {sorted(bundle_counts)})"
        )

    if conflicting:
        errors.append(
            f"forbidden unnamespaced replacement of conflicting shared asset(s) ({len(conflicting)}): "
            + ", ".join(sorted(set(conflicting))[:5])
        )

    if expected_game_build is not None and mod.get("game_version") != int(expected_game_build):
        errors.append(
            f"header game_version {mod.get('game_version')} != expected_game_build {int(expected_game_build)}"
        )

    if expected_fingerprint is not None:
        exp_fp = str(expected_fingerprint).strip().lower()
        got_fp = str(mod.get("header_hash") or "").strip().lower()
        if got_fp != exp_fp:
            errors.append(f"header_hash {got_fp!r} != expected_fingerprint {exp_fp!r}")

    expected_media_norm: dict[str, list[str]] = {"ebx": [], "res": [], "chunks": []}
    missing_media: list[str] = []
    if expected_media is not None:
        for key in ("ebx", "res", "chunks"):
            values = expected_media.get(key) or ()
            expected_media_norm[key] = sorted(
                {str(value).strip().lower() for value in values if str(value).strip()}
            )
        names_by_type: dict[str, set[str]] = {"ebx": set(), "res": set(), "chunk": set()}
        for res in resources:
            rtype = str(res.get("type") or "")
            if rtype not in names_by_type:
                continue
            # N2 (audit-cp M-6179): a bundle-only record (index -1) or a record with no
            # payload data cannot prove the media reached the export; count only real
            # payload-bearing resources.
            if int(res.get("index", -1)) < 0 or int(res.get("data_size") or 0) <= 0:
                continue
            name_norm = _norm(str(res.get("name") or ""))
            if name_norm:
                names_by_type[rtype].add(name_norm)
        for key, rtype in (("ebx", "ebx"), ("res", "res"), ("chunks", "chunk")):
            for expected_name in expected_media_norm[key]:
                if expected_name not in names_by_type[rtype]:
                    missing_media.append(f"{rtype}:{expected_name}")
        if missing_media:
            errors.append(
                f"exported .fbmod is missing expected in-place media resource(s) "
                f"({len(missing_media)}): " + ", ".join(missing_media[:5])
            )

    if errors:
        raise BuildVerificationError(
            f".fbmod verification failed for {path}: " + "; ".join(errors),
            errors=errors,
        )

    return {
        "ok": True,
        "path": str(path),
        "title": mod.get("title"),
        "author": mod.get("author"),
        "version": mod.get("version"),
        "category": mod.get("category"),
        "profile": mod.get("profile"),
        "format": mod.get("format"),
        "game_version": mod.get("game_version"),
        "header_hash": mod.get("header_hash"),
        "file_size": mod.get("file_size"),
        "data_count": mod.get("data_count"),
        "resource_count": len(resources),
        "resources_by_type": dict(type_counts),
        "bundles": {str(k): v for k, v in sorted(bundle_counts.items())},
        "required_bundles_checked": req_list,
        "non_empty_payloads": non_empty_payloads,
        "encrypted_payloads": encrypted_payloads,
        "unencrypted_payloads": [],
        "conflicting_replacements": [],
        "expected_media": expected_media_norm,
        "missing_media": missing_media,
    }


def build_acceptance_markdown(receipt: dict[str, Any]) -> str:
    """Emit the Seat-1 PC acceptance brief reusing §2.5 of OWNED_PRESENTATION_MOD_PLAN.md."""
    fbmod_path = receipt.get("fbmod_path") or str(DEFAULT_BUILD_DIR / "mu_presentation.fbmod")
    fbmod_sha = receipt.get("fbmod_sha256") or "(pending build)"
    info = receipt.get("info") if isinstance(receipt.get("info"), dict) else {}
    preflight_res = receipt.get("preflight") if isinstance(receipt.get("preflight"), dict) else {}
    inspect_res = receipt.get("inspect") if isinstance(receipt.get("inspect"), dict) else {}
    deferred_steps = receipt.get("deferred_steps") if isinstance(receipt.get("deferred_steps"), list) else []

    game_build = info.get("game_build") or inspect_res.get("game_version") or "unknown"
    fingerprint = info.get("fingerprint") or inspect_res.get("header_hash") or "unknown"
    verdict = preflight_res.get("verdict") or "not run"
    manifest_count = receipt.get("manifest_count")

    lines = [
        "# Mu Presentation (`Mu_Presentation.fbmod`) — Seat-1 PC Acceptance Brief",
        "",
        "Generated from `OWNED_PRESENTATION_MOD_PLAN.md` §2.5. Execute only inside a "
        "`CLAIM · Madden PC (Seat 1)` session with `MMCModManager.exe` closed before install.",
        "",
        "## Build Artifact Summary",
        "",
        f"- **Artifact:** `{fbmod_path}` (install name: `Mu_Presentation.fbmod`)",
        f"- **SHA-256:** `{fbmod_sha}`",
        f"- **Game build / fingerprint:** `{game_build}` / `{fingerprint}`",
        f"- **Preflight verdict:** `{verdict}`",
        f"- **Manifest specs:** `{manifest_count if manifest_count is not None else 'n/a'}` "
        f"(deferred gaps: `{len(deferred_steps)}`)",
        f"- **Build status:** `{receipt.get('status') or ('partial' if deferred_steps else 'complete')}`"
        + (
            " — **partial: deferred specs are not in this artifact, so this is not Build-1 acceptance.**"
            if (deferred_steps or receipt.get("complete") is False)
            else ""
        ),
        "",
        "## Pre-Launch & Install Gate",
        "",
        "1. Verify build stamp before launching Madden 27:",
        "   ```bash",
        f"   python3 -m tools.presentation_builder check-stamp --mod {fbmod_path}",
        "   ```",
        "2. Confirm `MMCModManager.exe` is closed, then install into `Mu Test` (never modify `Mu Base`):",
        "   ```bash",
        f"   python3 -m tools.presentation_builder install-brief --mod {fbmod_path} --pack \"Mu Test\" --apply",
        "   ```",
        "",
        "## §2.5 Acceptance Matrix (One Madden Process, No Pack Swaps or Restarts)",
        "",
        "All five rows below must pass before Build 1 is signed off:",
        "",
        "1. **Cold startup & base stability:** Launch `Mu_Presentation.fbmod` alone first, reach "
        "`FRANCHISE_LANDING`, and hold **>90 s**; then install in `Mu Test` and pass **2 consecutive "
        "launches** (`MADDEN_FAILURES.md` §6 — treat 1 isolated base crash off the 40-mod stack as "
        "noise unless repeated twice in a row).",
        "2. **Same-stadium AFC → NFC → AFC switching (`CAREER-TUNE-PRES-R3CF` / `G0`):** Run "
        "`DEN at CAR` (CBS) → `CAR at NO` (FOX) → `BAL at CAR` (CBS) in one Madden process without "
        "pack changes or restarts; verify scorebug, watermark, and fonts switch cleanly with zero "
        "stale network leakage. Keep JR's Quick Play / Advanced Settings **`First Choice = Receive`** "
        "rule on any Quick Play control (`MOD_APPLIED_ASSET_RECOVERY.md`).",
        "3. **5-network coverage (`CBS`, `FOX`, `TNF`, `SNF`, `MNF`):** Verify scorebugs, watermarks, "
        "night openings (`prg_sizzle_flow_p`), and **AFC-away night precedence** (a `CBS` away team "
        "in a night slot still shows `TNF`/`SNF`/`MNF`, never CBS).",
        "4. **Holiday bypass:** Verify `Halloween` (`CAR at GB`) and `Thanksgiving` (`CAR at TB`) "
        "retain the Madden holiday theme while weekday/time predicates route broadcast graphics "
        "cleanly, and ordinary afternoon fallback works afterward.",
        "5. **Halftime & replay controls (`DYNAMIC_PRESENTATION_HANDOFF.md`):** Run "
        "`Texans at Browns` (CBS, full + skipped halftime) and `Panthers at Saints` (FOX, full + "
        "skipped halftime) in one process: 1 appropriate intro, clean report + outro on full playback "
        "(no mixed CBS/FOX outro), correct wipe on skip, and ordinary replay-in/out wipes (`v0.37` "
        "reference).",
        "",
    ]
    if deferred_steps:
        lines.extend(
            [
                "## Deferred Gaps Recorded in This Build",
                "",
                f"This build recorded **{len(deferred_steps)}** deferred manifest entry/entries "
                "that were not mapped to an MmcHarness step. See `build_receipt.json` "
                "(`deferred_steps`) for exact staged paths.",
                "",
            ]
        )
    residuals = (
        receipt.get("out_of_scope_media_gaps")
        if isinstance(receipt.get("out_of_scope_media_gaps"), list)
        else []
    )
    if residuals:
        lines.extend(
            [
                "## Out-of-Scope Media Residuals",
                "",
                f"This build records **{len(residuals)}** explicit `out_of_scope_media_gaps` "
                "rows that are not in the generated manifest (no silent omission):",
                "",
            ]
        )
        for row in residuals:
            row_id = row.get("id", "") if isinstance(row, dict) else str(row)
            row_reason = row.get("reason", "") if isinstance(row, dict) else ""
            lines.append(f"- `{row_id}` — {row_reason}")
        lines.append("")
    return "\n".join(lines)


def _harness_sha256() -> tuple[str, str | None]:
    exe = mod_harness.harness_path()
    exe_path = Path(exe)
    try:
        if exe_path.is_file():
            return exe, sha256_file(exe_path)
    except OSError:
        pass
    return exe, None


def _next_numbered_previous_paths(fbmod_path: Path, receipt_path: Path) -> tuple[Path, Path]:
    """Return the next free numbered `.previous` pair used to rotate older backups."""
    stem, suffix = fbmod_path.stem, fbmod_path.suffix
    receipt_stem, receipt_suffix = receipt_path.stem, receipt_path.suffix
    index = 1
    while True:
        numbered_fbmod = fbmod_path.with_name(f"{stem}.previous.{index}{suffix}")
        numbered_receipt = receipt_path.with_name(
            f"{receipt_stem}.previous.{index}{receipt_suffix}"
        )
        if not numbered_fbmod.exists() and not numbered_receipt.exists():
            return numbered_fbmod, numbered_receipt
        index += 1


def _sideline_previous_build(fbmod_path: Path, receipt_path: Path) -> None:
    """Move an existing mod and its receipt as a pair to `.previous` without overwriting.

    N4 (audit-cp M-6188): the old `.previous` pair is rotated to `.previous.1`,
    `.previous.2`, ... before a newer pair takes the `.previous` names, so repeated
    builds never drop an earlier mod silently. The receipt moves beside its mod so a
    refused rebuild leaves the old mod's receipt readable next to it.
    """
    if not fbmod_path.exists():
        return
    previous_fbmod = fbmod_path.with_name(f"{fbmod_path.stem}.previous{fbmod_path.suffix}")
    previous_receipt = receipt_path.with_name(
        f"{receipt_path.stem}.previous{receipt_path.suffix}"
    )
    if previous_fbmod.exists() or previous_receipt.exists():
        numbered_fbmod, numbered_receipt = _next_numbered_previous_paths(
            fbmod_path, receipt_path
        )
        if previous_fbmod.exists():
            previous_fbmod.replace(numbered_fbmod)
        if previous_receipt.exists():
            previous_receipt.replace(numbered_receipt)
    fbmod_path.replace(previous_fbmod)
    if receipt_path.exists():
        receipt_path.replace(previous_receipt)


def run_build(
    *,
    manifest_path: str | Path | None = None,
    build_dir: str | Path | None = None,
    assets_root: str | Path | None = None,
    afc_ids: str = DEFAULT_AFC_IDS,
    dry_run: bool = False,
    skip_preflight: bool = False,
    harness_runner: Callable[[list[str]], dict[str, Any]] | None = None,
    info_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build ``Mu_Presentation.fbmod`` offline from a fresh ``.fbproject`` (or emit a dry-run plan)."""
    build_path = Path(build_dir) if build_dir is not None else DEFAULT_BUILD_DIR
    project_path = build_path / "mu_presentation.fbproject"
    fbmod_path = build_path / "mu_presentation.fbmod"
    rejected_fbmod_path = fbmod_path.with_name(f"{fbmod_path.stem}.rejected{fbmod_path.suffix}")

    if manifest_path is not None:
        specs = load_manifest(manifest_path)
    else:
        # L3: resolve the default recovered-assets root so the r5/hud_selective_plan.json
        # closure cross-check runs by default instead of being skipped with assets_root=None.
        if assets_root is None:
            assets_root = default_assets_root()
        specs = generate_default_manifest(assets_root=assets_root)

    errors = validate_manifest(specs)
    if errors:
        raise BuildError(
            f"Manifest validation failed ({len(errors)} error(s)): " + "; ".join(errors[:5])
        )

    overwrite_rows = original_identity_overwrites(specs)
    media_overwrite_rows = in_place_media_overwrites(specs)
    exact_overwrite_rows = exact_path_overwrites(specs)
    if manifest_path is None:
        # D35 names exactly these 17 paths plus the 25 Build 1B media owner paths; a
        # default-manifest build that has lost one is a deliberate change to the allow-list,
        # never a silent omission.
        declared = {row["file"].strip().lower() for row in overwrite_rows}
        missing = sorted(set(ORIGINAL_IDENTITY_OVERWRITES) - declared)
        if missing:
            raise BuildError(
                f"default manifest is missing {len(missing)} of D35's 17 original-identity "
                f"destinations: {missing[:5]}"
            )
        declared_media = {row["file"].strip().lower() for row in media_overwrite_rows}
        missing_media = sorted(
            {path.lower() for path in IN_PLACE_MEDIA_OWNER_PATHS} - declared_media
        )
        if missing_media:
            raise BuildError(
                f"default manifest is missing {len(missing_media)} of Build 1B's 25 approved "
                f"in-place media owner paths: {missing_media[:5]}"
            )
        declared_exact = {row["file"].strip().lower() for row in exact_overwrite_rows}
        missing_exact = sorted(
            {path.lower() for path in U1R_EXACT_PATH_OVERWRITES} - declared_exact
        )
        if missing_exact:
            raise BuildError(
                f"default manifest is missing {len(missing_exact)} of the 3 M-6194 exact paths "
                f"used by Build 1 / U1R: {missing_exact[:5]}"
            )
        # F4 (audit-cp M-6160): owner paths alone do not catch a dropped movie EBX/chunk.
        # Every Build 1B owner must retain its full spec shape: 24 movie owners have
        # exactly one movie ebx_edit and one movie_chunk, plus exactly one flow_res.
        media_specs = [s for s in specs if is_in_place_media_spec(s)]
        flow_specs = [s for s in media_specs if s.kind == "flow_res"]
        if len(flow_specs) != 1:
            raise BuildError(
                "default manifest must contain exactly 1 approved flow_res spec for Build 1B; "
                f"found {len(flow_specs)}"
            )
        flow_owner = flow_specs[0].dest_asset.strip().lower()
        ebx_owner_counts: Counter[str] = Counter()
        chunk_owner_counts: Counter[str] = Counter()
        for spec in media_specs:
            owner = spec.dest_asset.split("#chunk:", 1)[0].strip().lower()
            if spec.kind == "ebx_edit":
                ebx_owner_counts[owner] += 1
            elif spec.kind == "movie_chunk":
                chunk_owner_counts[owner] += 1
        movie_owner_paths = sorted(
            {path.lower() for path in IN_PLACE_MEDIA_OWNER_PATHS} - {flow_owner}
        )
        for owner in movie_owner_paths:
            if ebx_owner_counts[owner] != 1:
                raise BuildError(
                    f"default manifest must contain exactly 1 movie ebx_edit for owner {owner!r}; "
                    f"found {ebx_owner_counts[owner]}"
                )
            if chunk_owner_counts[owner] != 1:
                raise BuildError(
                    f"default manifest must contain exactly 1 movie_chunk for owner {owner!r}; "
                    f"found {chunk_owner_counts[owner]}"
                )

    if dry_run:
        steps = plan_build(specs, build_path, staged_receipt=None, afc_ids=afc_ids)
        deferred_steps = [s for s in steps if s["kind"] == "manual_or_deferred_step"]
        # M1: a build plan containing deferred movie/flow specs is partial, not a success.
        complete = len(deferred_steps) == 0
        return {
            "ok": complete,
            "complete": complete,
            "status": "complete" if complete else "partial",
            "dry_run": True,
            "build_dir": str(build_path),
            "project_path": str(project_path),
            "fbmod_path": str(fbmod_path),
            "manifest_path": str(manifest_path) if manifest_path is not None else None,
            "manifest_count": len(specs),
            "afc_ids": _validate_afc_ids(afc_ids),
            "step_count": len(steps),
            "harness_step_count": sum(1 for s in steps if s["kind"] == "harness"),
            "deferred_step_count": len(deferred_steps),
            "deferred_spec_kinds": dict(
                Counter(s.get("spec_kind") for s in deferred_steps)
            ),
            "original_identity_overwrites": overwrite_rows,
            "in_place_media_overwrites": media_overwrite_rows,
            "exact_path_overwrites": exact_overwrite_rows,
            "routing": {
                **routing_summary(specs),
                **routing_clone_inventory(specs, steps),
            },
            "known_media_gaps": known_media_gaps() if manifest_path is None else [],
            "known_media_gap_count": len(known_media_gaps()) if manifest_path is None else 0,
            "out_of_scope_media_gaps": (
                out_of_scope_media_gaps() if manifest_path is None else []
            ),
            "out_of_scope_media_gap_count": (
                len(out_of_scope_media_gaps()) if manifest_path is None else 0
            ),
            "source_summary": source_summary(specs),
            "template_mapping": template_mapping_summary(specs),
            "allow_list_path": str(allow_list_path(build_path)),
            "qa_csv_path": str(build_path / QA_CSV_FILENAME),
            "steps": steps,
            "deferred_steps": deferred_steps,
        }

    runner = harness_runner or mod_harness.run
    if info_data is not None:
        info = dict(info_data)
    else:
        info = runner(["info"])

    if not isinstance(info, dict):
        raise BuildVerificationError("MmcHarness info did not return a JSON object")

    if not skip_preflight and info.get("ebx_readable") is not True:
        raise BuildVerificationError(
            f"MmcHarness info reports ebx_readable={info.get('ebx_readable')!r} (WRITER_BLOCKED); "
            "cannot build EBX graphs without initfs readability"
        )

    staged_receipt = stage_assets(
        specs,
        build_path / "work",
        assets_root=assets_root,
        validate=False,
    )

    build_path.mkdir(parents=True, exist_ok=True)
    (build_path / "work" / "readback").mkdir(parents=True, exist_ok=True)
    # N1/N4 (audit-cp M-6179/M-6188): nothing moves until manifest validation, `info`
    # and staging have passed; then move the old mod and receipt as a pair to `.previous`
    # (rotating any older pair) so an early refusal never sidelines a good mod and a
    # later refused rebuild keeps the old receipt readable beside its `.previous` mod.
    _sideline_previous_build(fbmod_path, build_path / "build_receipt.json")
    # Delete any stale .fbproject so every build starts from a fresh vanilla graph.
    if project_path.exists():
        project_path.unlink()

    # D35: write the enumerated allow-list before any harness step runs named it.
    allow_path, overwrite_rows = write_original_identity_allow_list(specs, build_path)

    planned_steps = plan_build(
        specs,
        build_path,
        staged_receipt=staged_receipt,
        afc_ids=afc_ids,
        allow_list_file=allow_path,
    )
    executed_steps: list[dict[str, Any]] = []
    deferred_steps: list[dict[str, Any]] = []

    for index, step in enumerate(planned_steps):
        if step["kind"] == "manual_or_deferred_step":
            entry = {**step, "status": "deferred", "result": None}
            deferred_steps.append(entry)
            executed_steps.append(entry)
            continue
        try:
            res = runner(step["command"])
        except mod_harness.HarnessError as exc:
            # H2.3: report the refusal with the offending spec instead of dying mid-build.
            refusal = {
                "schema_version": 1,
                "ok": False,
                "complete": False,
                "status": "refused",
                "refused": True,
                "build_dir": str(build_path),
                "project_path": str(project_path),
                "fbmod_path": str(fbmod_path),
                "manifest_path": str(manifest_path) if manifest_path is not None else None,
                "manifest_count": len(specs),
                "step_index": index,
                "step": {**step, "status": "refused"},
                "verb": step["verb"],
                "asset_key": step.get("asset_key"),
                "dest_asset": step.get("dest_asset"),
                "command": step["command"],
                "error": str(exc),
                "harness_result": getattr(exc, "result", None),
                "steps": executed_steps + [{**step, "status": "refused"}],
                "receipt_path": str(build_path / "build_receipt.json"),
            }
            refusal_path = build_path / "build_receipt.json"
            refusal_path.write_text(json.dumps(refusal, indent=2) + "\n", encoding="utf-8")
            raise BuildError(
                f"MmcHarness refused step {index} ({step['verb']} {step.get('asset_key')!r} "
                f"-> {step.get('dest_asset')!r}): {exc} (receipt: {refusal_path})"
            ) from exc
        executed_steps.append({**step, "status": "ok", "result": res})

    try:
        inspect_summary = verify_exported_fbmod(
            fbmod_path,
            expected_game_build=None if skip_preflight else info.get("game_build"),
            expected_fingerprint=None if skip_preflight else info.get("fingerprint"),
            expected_media=in_place_media_export_requirements(specs),
        )

        preflight_result = preflight.check_stamp(fbmod_path, info=info)
        if not skip_preflight and preflight_result.get("verdict") != preflight.VERDICT_MATCH:
            reasons = "; ".join(preflight_result.get("reasons") or [])
            raise BuildVerificationError(
                f"post-export preflight failed with verdict {preflight_result.get('verdict')!r}: {reasons}",
                errors=list(preflight_result.get("reasons") or []),
            )
    except BuildError as exc:
        # N1: a rejected export must not stay at the install path beside an older complete
        # receipt; move it aside and write a refused receipt with the manifest count.
        if fbmod_path.exists():
            fbmod_path.replace(rejected_fbmod_path)
        refusal = {
            "schema_version": 1,
            "ok": False,
            "complete": False,
            "status": "refused",
            "refused": True,
            "build_dir": str(build_path),
            "project_path": str(project_path),
            "fbmod_path": str(fbmod_path),
            "rejected_fbmod_path": str(rejected_fbmod_path),
            "manifest_path": str(manifest_path) if manifest_path is not None else None,
            "manifest_count": len(specs),
            "error": str(exc),
            "errors": list(getattr(exc, "errors", [str(exc)])),
            "steps": executed_steps,
            "receipt_path": str(build_path / "build_receipt.json"),
        }
        refusal_path = build_path / "build_receipt.json"
        refusal_path.write_text(json.dumps(refusal, indent=2) + "\n", encoding="utf-8")
        raise

    fbmod_sha256 = sha256_file(fbmod_path)
    harness_exe, harness_sha256 = _harness_sha256()
    acceptance_path = build_path / "ACCEPTANCE.md"
    receipt_path = build_path / "build_receipt.json"
    qa_csv_path = write_qa_csv(
        overwrite_rows + media_overwrite_rows + exact_overwrite_rows,
        executed_steps,
        build_path,
    )
    # M1: a build plan that still contains any deferred spec is partial and must not claim
    # success; the default manifest now plans zero deferred steps.
    complete = len(deferred_steps) == 0

    receipt: dict[str, Any] = {
        "schema_version": 1,
        "ok": complete,
        "complete": complete,
        "status": "complete" if complete else "partial",
        "dry_run": False,
        "built_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "build_dir": str(build_path),
        "project_path": str(project_path),
        "fbmod_path": str(fbmod_path),
        "fbmod_sha256": fbmod_sha256,
        "harness_path": harness_exe,
        "harness_sha256": harness_sha256,
        "manifest_path": str(manifest_path) if manifest_path is not None else None,
        "manifest_count": len(specs),
        "afc_ids": _validate_afc_ids(afc_ids),
        "info": info,
        "staging": {
            "receipt_path": staged_receipt.get("receipt_path"),
            "total_specs": staged_receipt.get("total_specs"),
            "staged_files": staged_receipt.get("staged_files"),
            "baseline_count": staged_receipt.get("baseline_count"),
            "override_count": staged_receipt.get("override_count"),
            "structural_count": staged_receipt.get("structural_count"),
            "converted_count": staged_receipt.get("converted_count"),
            "owned_generated_count": staged_receipt.get("owned_generated_count"),
        },
        "inspect": inspect_summary,
        "preflight": preflight_result,
        "preflight_skipped": bool(skip_preflight),
        "step_count": len(executed_steps),
        "harness_step_count": sum(1 for s in executed_steps if s["kind"] == "harness"),
        "deferred_step_count": len(deferred_steps),
        "deferred_spec_kinds": dict(Counter(s.get("spec_kind") for s in deferred_steps)),
        "steps": executed_steps,
        "deferred_steps": deferred_steps,
        "original_identity_overwrites": overwrite_rows,
        "in_place_media_overwrites": media_overwrite_rows,
        "exact_path_overwrites": exact_overwrite_rows,
        "routing": {
            **routing_summary(specs),
            **routing_clone_inventory(specs, executed_steps),
        },
        "known_media_gaps": known_media_gaps() if manifest_path is None else [],
        "known_media_gap_count": len(known_media_gaps()) if manifest_path is None else 0,
        "out_of_scope_media_gaps": (
            out_of_scope_media_gaps() if manifest_path is None else []
        ),
        "out_of_scope_media_gap_count": (
            len(out_of_scope_media_gaps()) if manifest_path is None else 0
        ),
        "source_summary": source_summary(specs),
        "template_mapping": template_mapping_summary(specs),
        "allow_list_path": str(allow_path),
        "qa_csv_path": str(qa_csv_path),
        "acceptance_path": str(acceptance_path),
        "receipt_path": str(receipt_path),
    }

    acceptance_path.write_text(build_acceptance_markdown(receipt), encoding="utf-8")
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


def _presentation_target_name(mod_path: Path) -> str:
    if mod_path.name.lower() == "mu_presentation.fbmod":
        return "Mu_Presentation.fbmod"
    return mod_install.target_name(str(mod_path))


def install_brief(
    *,
    mod_path: str | Path | None = None,
    pack: str = mod_install.DEFAULT_PACK,
    apply: bool = False,
    preflight_result: dict[str, Any] | None = None,
    info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Emit the Seat-1 PC install brief (or install into a test pack when ``apply=True``).

    Always refuses ``pack == "Mu Base"`` (case-insensitive). When ``apply=False``,
    never invokes ``tools.mod_builder.install.install`` and never touches ``Mods/``
    or ``manager_config.json``. ``apply=True`` runs ``check_stamp`` first (L1: it used to
    skip preflight) and refuses to install unless the verdict is ``MATCH``; pass
    ``preflight_result``/``info`` in tests instead of touching a live game.
    """
    pack_norm = (pack or "").strip()
    if not pack_norm or pack_norm.lower() == "mu base":
        raise mod_install.InstallError(
            "refusing to target 'Mu Base': JR keeps that pack by hand; use 'Mu Test' or another test pack"
        )

    resolved_mod = Path(mod_path) if mod_path is not None else DEFAULT_BUILD_DIR / "mu_presentation.fbmod"
    target_filename = _presentation_target_name(resolved_mod)
    preflight_cmd = f"python3 -m tools.presentation_builder check-stamp --mod {shlex.quote(str(resolved_mod))}"
    install_cmd = (
        f"python3 -m tools.presentation_builder install-brief "
        f"--mod {shlex.quote(str(resolved_mod))} --pack {shlex.quote(pack_norm)} --apply"
    )

    receipt_for_md: dict[str, Any] = {
        "fbmod_path": str(resolved_mod),
        "build_dir": str(resolved_mod.parent),
    }
    warnings: list[str] = []
    receipt_error: str | None = None
    sibling_receipt = resolved_mod.parent / "build_receipt.json"
    if sibling_receipt.is_file():
        try:
            loaded = json.loads(sibling_receipt.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            # ValueError also covers UnicodeDecodeError from a non-UTF-8 receipt.
            loaded = None
            warning = (
                f"sibling build_receipt.json could not be read ({exc}); cannot verify the mod "
                "matches a complete build receipt — rebuild before installing"
            )
            warnings.append(warning)
            receipt_error = warning
        else:
            if not isinstance(loaded, dict):
                warning = (
                    "sibling build_receipt.json is not a JSON object; cannot verify the mod "
                    "matches a complete build receipt — rebuild before installing"
                )
                warnings.append(warning)
                receipt_error = warning
            else:
                receipt_for_md = loaded
                receipt_manifest_count = loaded.get("manifest_count")
                current_manifest_count = len(generate_default_manifest())
                if (
                    isinstance(receipt_manifest_count, int)
                    and receipt_manifest_count != current_manifest_count
                ):
                    warnings.append(
                        f"sibling build_receipt.json manifest_count {receipt_manifest_count} "
                        f"differs from the current default manifest ({current_manifest_count}); "
                        "this artifact is stale relative to the current manifest — rebuild before installing"
                    )
                status = loaded.get("status")
                if status != "complete":
                    warning = (
                        f"sibling build_receipt.json status is {status!r}, not 'complete'; "
                        f"refusing to trust {resolved_mod.name} — rebuild before installing"
                    )
                    warnings.append(warning)
                    receipt_error = receipt_error or warning
                expected_sha = loaded.get("fbmod_sha256")
                try:
                    actual_sha = sha256_file(resolved_mod) if resolved_mod.is_file() else None
                except OSError:
                    actual_sha = None
                if (
                    not isinstance(expected_sha, str)
                    or not expected_sha.strip()
                    or actual_sha is None
                    or expected_sha.strip().lower() != actual_sha.lower()
                ):
                    detail = (
                        "mod file is missing"
                        if actual_sha is None
                        else f"fbmod_sha256 {expected_sha!r} != file {actual_sha!r}"
                    )
                    warning = (
                        f"sibling build_receipt.json does not match {resolved_mod.name} ({detail}); "
                        "rebuild before installing"
                    )
                    warnings.append(warning)
                    receipt_error = receipt_error or warning
    else:
        warning = (
            "no sibling build_receipt.json found; cannot verify the mod matches a complete build receipt"
        )
        warnings.append(warning)
        # N5 (audit-cp M-6188): absence of a receipt is not evidence; --apply refuses it
        # like a corrupt or non-complete receipt (dry mode still reports the warning).
        receipt_error = receipt_error or warning

    if apply and receipt_error is not None:
        raise mod_install.InstallError(f"refusing --apply: {receipt_error}")
    acceptance_md = build_acceptance_markdown(receipt_for_md)
    stamp = preflight_result
    if apply and stamp is None:
        stamp = preflight.check_stamp(resolved_mod, info=info)
    result: dict[str, Any] = {
        "ok": True,
        "applied": False,
        "mod_path": str(resolved_mod),
        "target_name": target_filename,
        "pack": pack_norm,
        "preflight": stamp,
        "claim_required": "CLAIM · Madden PC (Seat 1)",
        "prerequisites": [
            "Hold CLAIM · Madden PC (Seat 1) before installing or launching Madden 27",
            "Close MMCModManager.exe before running --apply",
            f"Run preflight stamp check: {preflight_cmd}",
        ],
        "preflight_command": preflight_cmd,
        "install_command": install_cmd,
        "acceptance_summary": acceptance_md,
        "warnings": warnings,
    }

    if apply:
        if receipt_error is not None:
            raise mod_install.InstallError(f"refusing --apply: {receipt_error}")
        if not isinstance(stamp, dict) or stamp.get("verdict") != preflight.VERDICT_MATCH:
            verdict = stamp.get("verdict") if isinstance(stamp, dict) else "not run"
            reasons = "; ".join((stamp or {}).get("reasons") or []) if isinstance(stamp, dict) else ""
            raise mod_install.InstallError(
                f"refusing --apply: preflight verdict is {verdict!r}, not {preflight.VERDICT_MATCH!r}"
                + (f" ({reasons})" if reasons else "")
                + f"; run: {preflight_cmd}"
            )
        installed = mod_install.install(
            str(resolved_mod),
            pack=pack_norm,
            name=target_filename,
        )
        result["applied"] = True
        result["install_result"] = installed

    return result
