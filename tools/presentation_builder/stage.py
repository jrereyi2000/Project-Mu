"""Asset stager for owned presentation builds (OWNED_PRESENTATION_MOD_PLAN §2.2, U2).

Resolves each AssetSpec's swap_override (when supplied) or baseline payload under
MU_PRESENTATION_ASSETS (default: verify_output/dynamic_presentation/2026-11-01),
verifies pinned SHA-256 digests on baseline payloads, copies staged payloads into
<work_dir>/staged/, and writes <work_dir>/staging_receipt.json.

Texture payloads (raw chunk ``.bin`` + 184-byte RES descriptor, or Oodle
``.casrecord`` chunk + stored RES ``.casrecord`` with a pinned decoded fixture)
are wrapped deterministically in a format-preserving DX10 DDS (BC7/BC3/...)
using the descriptor's width, height, mip count and ``RenderFormat`` id; the
staged file keeps its key path with a ``.dds`` suffix and receipts record both
the source and staged SHA-256 plus the decoded chunk SHA-256.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
import zlib
from pathlib import Path
from typing import Any, Sequence

from .manifest import AssetSpec, spec_deferred_reason, validate_manifest
from .owned import generate_owned_texture_dds
from .texture import (
    TextureCodecError,
    build_dds_data,
    decode_cas_record,
    texture_format_info,
    texture_mip_chain_bytes,
    texture_res_info,
)

DEFAULT_ASSETS_REL = Path("verify_output/dynamic_presentation/2026-11-01")
SFNT_TRUETYPE_MAGIC = b"\x00\x01\x00\x00"
_VALID_SFNT_MAGICS = (b"\x00\x01\x00\x00", b"OTTO", b"true")
_IMAGE_SUFFIXES = (".png", ".tga", ".hdr", ".dds")
_CONVERTIBLE_TEXTURE_SUFFIXES = (".bin", ".casrecord")
_SAFE_KEY_RE = re.compile(r"[^A-Za-z0-9._-]+")
_REPO_ROOT = Path(__file__).resolve().parents[2]


class StagingError(RuntimeError):
    """Raised when manifest validation, payload resolution, or SHA-256 staging fails."""

    def __init__(
        self,
        message: str,
        *,
        missing: list[str] | None = None,
        mismatches: list[dict[str, str]] | None = None,
        validation_errors: list[str] | None = None,
    ) -> None:
        super().__init__(message)
        self.missing: list[str] = list(missing or [])
        self.mismatches: list[dict[str, str]] = list(mismatches or [])
        self.validation_errors: list[str] = list(validation_errors or [])


def default_assets_root(repo_root: str | Path | None = None) -> Path:
    """Resolve the default recovered presentation assets root directory."""
    env_override = os.environ.get("MU_PRESENTATION_ASSETS", "").strip()
    if env_override:
        return Path(env_override)
    base = Path(repo_root) if repo_root is not None else _REPO_ROOT
    return base / DEFAULT_ASSETS_REL


def sha256_file(path: str | Path) -> str:
    """Compute lowercase SHA-256 hex digest of a file."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_sfnt_magic(data: bytes) -> bool:
    """Return True if data begins with a recognized TrueType/OpenType SFNT signature."""
    return len(data) >= 12 and data[:4] in _VALID_SFNT_MAGICS


def read_sfnt_family_name(data: bytes) -> str | None:
    """Extract the SFNT `name` table Font Family string (nameID == 1), if present."""
    if not verify_sfnt_magic(data):
        return None
    num_tables = struct.unpack_from(">H", data, 4)[0]
    if len(data) < 12 + num_tables * 16:
        return None
    name_offset = None
    name_length = None
    for idx in range(num_tables):
        rec_off = 12 + idx * 16
        tag = data[rec_off : rec_off + 4]
        if tag == b"name":
            _, _, offset, length = struct.unpack_from(">4sIII", data, rec_off)
            name_offset, name_length = offset, length
            break
    if name_offset is None or name_length is None or name_offset + name_length > len(data):
        return None
    if name_length < 6:
        return None
    _, count, string_offset = struct.unpack_from(">HHH", data, name_offset)
    storage_base = name_offset + string_offset
    if storage_base > name_offset + name_length:
        return None
    fallback: str | None = None
    for idx in range(count):
        rec_off = name_offset + 6 + idx * 12
        if rec_off + 12 > name_offset + name_length:
            break
        platform_id, encoding_id, _lang_id, name_id, length, offset = struct.unpack_from(
            ">HHHHHH", data, rec_off
        )
        if name_id != 1:
            continue
        start = storage_base + offset
        end = start + length
        if end > name_offset + name_length:
            continue
        raw = data[start:end]
        if platform_id == 3 or (platform_id == 0):
            try:
                decoded = raw.decode("utf-16-be").strip("\x00").strip()
            except UnicodeDecodeError:
                continue
            if decoded:
                return decoded
        elif platform_id == 1:
            try:
                decoded = raw.decode("mac_roman", errors="ignore").strip("\x00").strip()
            except Exception:
                continue
            if decoded and fallback is None:
                fallback = decoded
    return fallback


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encode_gray8_png(width: int, height: int, pixels: bytes) -> bytes:
    """Encode raw 8-bit single-channel pixels as a deterministic grayscale PNG.

    Retained as a utility/test helper; texture staging now emits a DX10 DDS in
    the texture's actual block-compressed format.
    """
    if width <= 0 or height <= 0 or width > 16384 or height > 16384:
        raise ValueError(f"invalid PNG dimensions {width}x{height}")
    if len(pixels) != width * height:
        raise ValueError(
            f"raw 8-bit texture must have width*height={width * height} bytes, got {len(pixels)}"
        )
    raw = b"".join(
        b"\x00" + pixels[row * width : (row + 1) * width] for row in range(height)
    )

    def _chunk(kind: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    idat = zlib.compress(raw, 9)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", idat)
        + _chunk(b"IEND", b"")
    )


def texture_res_dimensions(res_payload: bytes) -> tuple[int, int]:
    """Read width/height from a raw 184-byte Madden Texture RES payload."""
    try:
        info = texture_res_info(res_payload)
    except TextureCodecError as exc:
        raise StagingError(str(exc)) from exc
    return int(info["width"]), int(info["height"])


def should_convert_texture_chunk(spec: AssetSpec) -> bool:
    """True when a texture payload stages as a format-preserving DX10 DDS.

    Covers the recovered raw chunk ``.bin`` + RES descriptor ``.bin`` rows and the
    vanilla CAS ``.casrecord`` chunk + RES ``.casrecord`` rows with a pinned decoded
    chunk fixture (M-5590). Unpinned Oodle ``.casrecord`` rows remain unchanged
    deferred payload copies, not hidden step-0 failures.
    """
    if spec.kind not in ("texture_clone", "texture_import"):
        return False
    payload_l = spec.payload_rel.strip().lower()
    if not payload_l or payload_l.endswith(_IMAGE_SUFFIXES):
        return False
    res_payload_l = str(spec.metadata.get("res_payload_rel") or "").strip().lower()
    if not payload_l.endswith(_CONVERTIBLE_TEXTURE_SUFFIXES) or not res_payload_l.endswith(
        _CONVERTIBLE_TEXTURE_SUFFIXES
    ):
        return False
    if payload_l.endswith(".casrecord"):
        decoded_rel = str(spec.metadata.get("decoded_payload_rel") or "").strip()
        decoded_sha = str(spec.metadata.get("decoded_payload_sha256") or "").strip()
        if not decoded_rel or not decoded_sha:
            return False
    return True


# Backwards-compatible name from the M-5581 raw-chunk fix.
def should_convert_raw_chunk_texture(spec: AssetSpec) -> bool:
    """Alias of :func:`should_convert_texture_chunk` (covers raw + CAS DDS staging)."""
    return should_convert_texture_chunk(spec)


def is_owned_generated_texture(spec: AssetSpec) -> bool:
    """True for a D52 owned texture generated deterministically by ``owned.py``."""
    return (
        spec.source_origin == "owned"
        and spec.kind == "texture_clone"
        and isinstance(spec.metadata.get("owned_replacement"), dict)
    )


def staged_payload_suffix(spec: AssetSpec, fallback: str | None = None) -> str:
    """Suffix the staged file will have (``.dds`` for converted/owned textures)."""
    if should_convert_texture_chunk(spec) or is_owned_generated_texture(spec):
        return ".dds"
    return fallback if fallback is not None else (Path(spec.payload_rel).suffix or ".bin")


def _safe_asset_rel(spec: AssetSpec, key: str, value: str) -> Path:
    rel = Path(value)
    if not str(value).strip() or rel.is_absolute() or ".." in rel.parts:
        raise StagingError(f"Unsafe {key} for {spec.key!r}: {value!r}")
    return rel


def _safe_staged_rel(spec: AssetSpec, src_path: Path, *, converted: bool = False) -> Path:
    """Compute a deterministic collision-free path relative to staged/."""
    safe_key = _SAFE_KEY_RE.sub("_", spec.key).strip("_") or "asset"
    suffix = ".dds" if converted else (src_path.suffix or ".bin")
    return Path(spec.network) / spec.asset_class / f"{safe_key}{suffix}"


def _prepare_texture_conversion(
    spec: AssetSpec,
    source_bytes: bytes,
    source_sha: str,
    assets_root: Path,
) -> dict[str, Any]:
    """Decode/decode-fixture a texture chunk + RES descriptor into a DX10 DDS."""
    res_rel = str(spec.metadata.get("res_payload_rel") or "")
    res_path_rel = _safe_asset_rel(spec, "res_payload_rel", res_rel)
    res_src = assets_root / res_path_rel
    if not res_src.is_file():
        raise StagingError(f"missing paired Texture RES descriptor for {spec.key!r}: {res_src}")
    res_file_bytes = res_src.read_bytes()
    res_sha = _sha256_bytes(res_file_bytes)
    res_payload_l = res_rel.strip().lower()
    try:
        if res_payload_l.endswith(".casrecord"):
            res_decoded, _res_cas_info = decode_cas_record(res_file_bytes)
        else:
            res_decoded = res_file_bytes
        res_meta = texture_res_info(res_decoded)
    except TextureCodecError as exc:
        raise StagingError(
            f"Texture RES descriptor decode failed for {spec.key!r} ({res_rel}): {exc}"
        ) from exc

    expected_guid = str(spec.metadata.get("chunk_guid") or "").strip().lower()
    if expected_guid and str(res_meta["chunk_guid"]).lower() != expected_guid:
        raise StagingError(
            f"Texture RES chunk GUID mismatch for {spec.key!r}: descriptor says "
            f"{res_meta['chunk_guid']}, metadata says {expected_guid}"
        )

    width = int(res_meta["width"])
    height = int(res_meta["height"])
    mip_count = int(res_meta["mip_count"])
    pixel_format = int(res_meta["pixel_format"])
    try:
        fmt = texture_format_info(pixel_format)
        expected_bytes = texture_mip_chain_bytes(width, height, mip_count, pixel_format)
    except TextureCodecError as exc:
        raise StagingError(f"texture format error for {spec.key!r}: {exc}") from exc

    payload_l = spec.payload_rel.strip().lower()
    cas_info: dict[str, Any] | None = None
    decoder = "raw-chunk"
    if payload_l.endswith(".casrecord"):
        decoded_fixture: bytes | None = None
        decoded_rel = str(spec.metadata.get("decoded_payload_rel") or "").strip()
        decoded_sha_pin = str(spec.metadata.get("decoded_payload_sha256") or "").strip().lower()
        if decoded_rel:
            fixture_rel = _safe_asset_rel(spec, "decoded_payload_rel", decoded_rel)
            fixture_path = assets_root / fixture_rel
            if not fixture_path.is_file():
                raise StagingError(
                    f"decoded CAS fixture missing for {spec.key!r}: {fixture_path} "
                    f"(pinned decoded_payload_rel={decoded_rel!r})"
                )
            decoded_fixture = fixture_path.read_bytes()
            actual_decoded_sha = _sha256_bytes(decoded_fixture)
            if decoded_sha_pin and actual_decoded_sha != decoded_sha_pin:
                raise StagingError(
                    f"decoded CAS fixture SHA-256 mismatch for {spec.key!r}: expected "
                    f"{decoded_sha_pin} != {actual_decoded_sha}"
                )
        try:
            decoded_chunk, cas_info = decode_cas_record(
                source_bytes, oodle_payload=decoded_fixture
            )
        except TextureCodecError as exc:
            raise StagingError(
                f"CAS record decode failed for {spec.key!r} ({spec.payload_rel}): {exc}"
            ) from exc
        uses_oodle = any(c in ("0x11", "0x15", "0x19") for c in cas_info["codecs"])
        decoder = "casrecord+oo2core-fixture" if uses_oodle else "casrecord-python"
    else:
        decoded_chunk = source_bytes
        decoder = "raw-chunk"

    if len(decoded_chunk) != expected_bytes:
        raise StagingError(
            f"texture chunk for {spec.key!r} decodes to {len(decoded_chunk)} B; "
            f"descriptor says {width}x{height} mips={mip_count} {fmt['name']} "
            f"(expected {expected_bytes} B)"
        )
    descriptor_chunk_size = int(res_meta.get("chunk_size") or 0)
    if descriptor_chunk_size and descriptor_chunk_size != expected_bytes:
        raise StagingError(
            f"Texture RES chunk size for {spec.key!r} is {descriptor_chunk_size} B, "
            f"expected {expected_bytes} B for {width}x{height} mips={mip_count} "
            f"{fmt['name']}"
        )
    try:
        dds_bytes = build_dds_data(width, height, mip_count, pixel_format, decoded_chunk)
    except TextureCodecError as exc:
        raise StagingError(f"DDS build failed for {spec.key!r}: {exc}") from exc

    conversion: dict[str, Any] = {
        "format": "dds",
        "pixel_format": fmt["name"],
        "dxgi_format": int(fmt["dxgi"]),
        "width": width,
        "height": height,
        "mips": mip_count,
        "source_bytes": len(source_bytes),
        "source_sha256": source_sha,
        "decoded_bytes": len(decoded_chunk),
        "decoded_sha256": _sha256_bytes(decoded_chunk),
        "res_payload_rel": res_rel,
        "res_sha256": res_sha,
        "staged_bytes": len(dds_bytes),
        "staged_sha256": _sha256_bytes(dds_bytes),
        "decoder": decoder,
    }
    if cas_info is not None:
        conversion["cas_blocks"] = int(cas_info["blocks"])
        conversion["cas_codecs"] = list(cas_info["codecs"])
    return {"dds": dds_bytes, "conversion": conversion}


def stage_assets(
    specs: Sequence[AssetSpec],
    work_dir: str | Path,
    assets_root: str | Path | None = None,
    *,
    validate: bool = True,
) -> dict[str, Any]:
    """Stage manifest payloads into <work_dir>/staged/ and emit staging_receipt.json.

    Rules:
    - Runs validate_manifest(specs) first when validate=True.
    - Resolves spec.swap_override when set (source="override"), skipping baseline
      SHA-256 pinning while still recording the override file's actual SHA-256.
    - Otherwise resolves assets_root / spec.payload_rel (source="baseline"), fails
      fast with all missing paths if any file is absent, and verifies payload_sha256
      when pinned (raising StagingError on any mismatch before copying).
    - Structural vanilla-derived specs (ebx_edit / ebx_clone with empty payload_rel
      and no swap_override) require no file copy and log source="vanilla_structural".
    - Texture chunks with a paired RES descriptor stage as a DX10 DDS in the
      format the descriptor declares (M-5590); receipts pin source, decoded and
      staged SHAs and the conversion metadata.
    """
    if validate:
        errors = validate_manifest(specs)
        if errors:
            raise StagingError(
                f"Manifest validation failed with {len(errors)} error(s): "
                + "; ".join(errors[:5]),
                validation_errors=errors,
            )

    root = Path(assets_root) if assets_root is not None else default_assets_root()
    work_path = Path(work_dir)
    staged_root = work_path / "staged"

    # Pass 1: resolve every spec and collect all missing inputs up front.
    plan: list[tuple[AssetSpec, str, Path | None]] = []
    missing: list[str] = []
    for spec in specs:
        if is_owned_generated_texture(spec):
            plan.append((spec, "owned_generated", None))
        elif spec.swap_override:
            src = Path(spec.swap_override)
            if not src.is_file():
                missing.append(f"{spec.key} (override): {src}")
            else:
                plan.append((spec, "override", src))
        elif not spec.payload_rel:
            if spec.kind in ("ebx_edit", "ebx_clone"):
                plan.append((spec, "vanilla_structural", None))
            else:
                missing.append(f"{spec.key}: missing payload_rel and no swap_override")
        else:
            p_rel = Path(spec.payload_rel)
            if p_rel.is_absolute() or ".." in p_rel.parts:
                raise StagingError(
                    f"Unsafe payload_rel for {spec.key!r}: {spec.payload_rel!r}"
                )
            src = root / p_rel
            if not src.is_file():
                missing.append(f"{spec.key}: {src}")
            elif should_convert_texture_chunk(spec):
                res_rel = str(spec.metadata.get("res_payload_rel") or "")
                res_p = Path(res_rel)
                if res_p.is_absolute() or ".." in res_p.parts or not res_rel.strip():
                    raise StagingError(
                        f"Unsafe res_payload_rel for {spec.key!r}: {res_rel!r}"
                    )
                res_src = root / res_p
                if not res_src.is_file():
                    missing.append(f"{spec.key} (res_payload): {res_src}")
                else:
                    plan.append((spec, "baseline", src))
            else:
                plan.append((spec, "baseline", src))

    if missing:
        preview = "; ".join(missing[:10])
        more = f" (+{len(missing) - 10} more)" if len(missing) > 10 else ""
        raise StagingError(
            f"Missing {len(missing)} presentation payload(s) under {root}: {preview}{more}",
            missing=missing,
        )

    # Pass 2: verify SHA-256 on all pinned baseline files before writing to staged/.
    verified: list[tuple[AssetSpec, str, Path | None, str | None, int, str | None]] = []
    mismatches: list[dict[str, str]] = []
    conversions: dict[str, dict[str, Any]] = {}
    for spec, source, src_path in plan:
        if source == "owned_generated":
            owned = spec.metadata.get("owned_replacement") or {}
            try:
                dds_bytes = generate_owned_texture_dds(spec.key)
            except Exception as exc:  # pragma: no cover - generator errors are explicit
                raise StagingError(f"owned texture generation failed for {spec.key!r}: {exc}") from exc
            actual_owned_sha = _sha256_bytes(dds_bytes)
            pin = str(owned.get("asset_sha256") or "").strip().lower()
            if pin and actual_owned_sha != pin:
                mismatches.append(
                    {
                        "key": spec.key,
                        "path": "<owned-generated>",
                        "expected_sha256": pin,
                        "actual_sha256": actual_owned_sha,
                    }
                )
                continue
            conversion = {
                "format": "dds",
                "pixel_format": str(owned.get("pixel_format_name") or "BC7_UNORM"),
                "dxgi_format": int(owned.get("dxgi_format") or 98),
                "width": int(owned.get("width") or 0),
                "height": int(owned.get("height") or 0),
                "mips": int(owned.get("mip_count") or 1),
                "source_bytes": 0,
                "source_sha256": None,
                "decoded_bytes": len(dds_bytes) - 148,
                "decoded_sha256": None,
                "staged_bytes": len(dds_bytes),
                "staged_sha256": actual_owned_sha,
                "decoder": "owned-procedural-bc7-v1",
                "generator": str(owned.get("recipe") or "procedural_bc7_v1"),
                "art_style": str((owned.get("art") or {}).get("style") or ""),
                "template_vanilla": str(owned.get("template") or ""),
            }
            conversions[spec.key] = {"dds": dds_bytes, "conversion": conversion}
            verified.append((spec, source, None, actual_owned_sha, len(dds_bytes), None))
            continue
        if src_path is None:
            verified.append((spec, source, None, None, 0, None))
            continue
        actual_sha = sha256_file(src_path)
        size_bytes = src_path.stat().st_size
        if source == "baseline" and spec.payload_sha256:
            if actual_sha.lower() != spec.payload_sha256.lower():
                mismatches.append(
                    {
                        "key": spec.key,
                        "path": str(src_path),
                        "expected_sha256": spec.payload_sha256.lower(),
                        "actual_sha256": actual_sha.lower(),
                    }
                )
                continue
        embedded_family: str | None = None
        if spec.asset_class == "font_ttf":
            embedded_family = read_sfnt_family_name(src_path.read_bytes())
        if should_convert_texture_chunk(spec) and source == "baseline":
            prepared = _prepare_texture_conversion(
                spec, src_path.read_bytes(), actual_sha, root
            )
            conversions[spec.key] = prepared
        verified.append((spec, source, src_path, actual_sha, size_bytes, embedded_family))

    if mismatches:
        summary = "; ".join(
            f"{m['key']} (expected {m['expected_sha256'][:12]}, got {m['actual_sha256'][:12]})"
            for m in mismatches[:5]
        )
        raise StagingError(
            f"SHA-256 mismatch on {len(mismatches)} baseline payload(s): {summary}",
            mismatches=mismatches,
        )

    # Pass 3: copy verified payloads into <work_dir>/staged/ and emit receipt.
    staged_root.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    override_count = 0
    baseline_count = 0
    structural_count = 0

    converted_count = 0
    generated_count = 0
    deferred_count = 0
    for spec, source, src_path, actual_sha, size_bytes, embedded_family in verified:
        dst_path: Path | None = None
        staged_rel: str | None = None
        prepared = conversions.get(spec.key)
        if src_path is not None or prepared is not None:
            if src_path is not None:
                rel_inside_staged = _safe_staged_rel(
                    spec, src_path, converted=prepared is not None
                )
            else:
                # Owned generated payloads have no source file; use the deterministic key path.
                safe_key = _SAFE_KEY_RE.sub("_", spec.key).strip("_") or "asset"
                rel_inside_staged = Path(spec.network) / spec.asset_class / f"{safe_key}.dds"
            dst_path = staged_root / rel_inside_staged
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            if prepared is not None:
                dst_path.write_bytes(prepared["dds"])
                if source == "owned_generated":
                    generated_count += 1
                else:
                    converted_count += 1
            else:
                shutil.copy2(src_path, dst_path)
            staged_rel = str(Path("staged") / rel_inside_staged)
            if source == "override":
                override_count += 1
            elif source == "owned_generated":
                pass
            else:
                baseline_count += 1
        else:
            structural_count += 1

        deferred_reason = spec_deferred_reason(spec)
        if deferred_reason is not None:
            deferred_count += 1
        entry: dict[str, Any] = {
            "key": spec.key,
            "network": spec.network,
            "asset_class": spec.asset_class,
            "kind": spec.kind,
            "dest_asset": spec.dest_asset,
            "source_origin": spec.source_origin,
            "source": source,
            "source_path": str(src_path) if src_path is not None else None,
            "staged_path": str(dst_path) if dst_path is not None else None,
            "staged_rel": staged_rel,
            "sha256": actual_sha,
            "staged_sha256": (
                prepared["conversion"]["staged_sha256"]
                if prepared is not None
                else (actual_sha if src_path is not None else None)
            ),
            "baseline_sha256": spec.payload_sha256 or None,
            "bytes": size_bytes,
        }
        if prepared is not None:
            if source == "owned_generated":
                entry["owned_generated"] = True
            else:
                entry["converted"] = True
            entry["conversion"] = prepared["conversion"]
        if deferred_reason is not None:
            entry["deferred_reason"] = deferred_reason
        if spec.font_family is not None:
            entry["font_family"] = spec.font_family
        if embedded_family is not None:
            entry["sfnt_embedded_family"] = embedded_family
        entries.append(entry)

    receipt_path = work_path / "staging_receipt.json"
    receipt: dict[str, Any] = {
        "schema_version": 1,
        "assets_root": str(root),
        "work_dir": str(work_path),
        "staged_dir": str(staged_root),
        "receipt_path": str(receipt_path),
        "total_specs": len(specs),
        "staged_files": baseline_count + override_count + generated_count,
        "baseline_count": baseline_count,
        "override_count": override_count,
        "structural_count": structural_count,
        "converted_count": converted_count,
        "owned_generated_count": generated_count,
        "deferred_count": deferred_count,
        "entries": entries,
    }
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt
