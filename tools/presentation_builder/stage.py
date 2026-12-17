"""Asset stager for owned presentation builds (OWNED_PRESENTATION_MOD_PLAN §2.2, U2).

Resolves each AssetSpec's swap_override (when supplied) or baseline payload under
MU_PRESENTATION_ASSETS (default: verify_output/dynamic_presentation/2026-11-01),
verifies pinned SHA-256 digests on baseline payloads, copies staged payloads into
<work_dir>/staged/, and writes <work_dir>/staging_receipt.json.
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

DEFAULT_ASSETS_REL = Path("verify_output/dynamic_presentation/2026-11-01")
SFNT_TRUETYPE_MAGIC = b"\x00\x01\x00\x00"
_VALID_SFNT_MAGICS = (b"\x00\x01\x00\x00", b"OTTO", b"true")
_IMAGE_SUFFIXES = (".png", ".tga", ".hdr", ".dds")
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
    """Encode raw 8-bit single-channel pixels as a deterministic grayscale PNG."""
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
    """Read width/height from a raw 184-byte Madden Texture RES payload (0x16/0x18 LE u16)."""
    if len(res_payload) < 0x1A:
        raise StagingError(
            f"Texture RES descriptor is too short ({len(res_payload)} B) to read width/height"
        )
    width = struct.unpack_from("<H", res_payload, 0x16)[0]
    height = struct.unpack_from("<H", res_payload, 0x18)[0]
    if width <= 0 or height <= 0 or width > 16384 or height > 16384:
        raise StagingError(f"Texture RES descriptor has invalid dimensions {width}x{height}")
    return width, height


def should_convert_raw_chunk_texture(spec: AssetSpec) -> bool:
    """True when a texture payload is a raw decoded chunk .bin paired with a raw RES descriptor.

    `import-texture` accepts only `.png/.tga/.hdr/.dds`; the recovered HUD/branding raw chunk
    payloads are raw WxH 8-bit pixels whose dimensions live in the paired 184-byte Texture RES
    descriptor. Such payloads are staged as deterministic grayscale PNGs. `.casrecord` (Oodle) and
    RES-descriptor-only payloads are left for the explicit deferred-gap reason.
    """
    if spec.kind not in ("texture_clone", "texture_import"):
        return False
    payload_l = spec.payload_rel.strip().lower()
    if not payload_l or payload_l.endswith(_IMAGE_SUFFIXES):
        return False
    res_payload_l = str(spec.metadata.get("res_payload_rel") or "").strip().lower()
    return payload_l.endswith(".bin") and res_payload_l.endswith(".bin")


def staged_payload_suffix(spec: AssetSpec, fallback: str | None = None) -> str:
    """Suffix the staged file will have (`.png` for converted raw texture chunks)."""
    if should_convert_raw_chunk_texture(spec):
        return ".png"
    return fallback if fallback is not None else (Path(spec.payload_rel).suffix or ".bin")


def _safe_staged_rel(spec: AssetSpec, src_path: Path, *, converted: bool = False) -> Path:
    """Compute a deterministic collision-free path relative to staged/."""
    safe_key = _SAFE_KEY_RE.sub("_", spec.key).strip("_") or "asset"
    suffix = ".png" if converted else (src_path.suffix or ".bin")
    return Path(spec.network) / spec.asset_class / f"{safe_key}{suffix}"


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
        if spec.swap_override:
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
            elif should_convert_raw_chunk_texture(spec):
                res_rel = str(spec.metadata.get("res_payload_rel") or "")
                res_p = Path(res_rel)
                if res_p.is_absolute() or ".." in res_p.parts:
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
        if should_convert_raw_chunk_texture(spec):
            try:
                res_rel = str(spec.metadata.get("res_payload_rel") or "")
                res_payload = (root / Path(res_rel)).read_bytes()
                width, height = texture_res_dimensions(res_payload)
                chunk_bytes = src_path.read_bytes()
                if len(chunk_bytes) != width * height:
                    raise StagingError(
                        f"raw texture chunk for {spec.key!r} is {len(chunk_bytes)} B; "
                        f"paired RES descriptor says {width}x{height} = {width * height} B "
                        "8-bit single-channel pixels"
                    )
                png_bytes = encode_gray8_png(width, height, chunk_bytes)
            except StagingError:
                raise
            except (OSError, ValueError) as exc:
                raise StagingError(
                    f"raw texture chunk staging failed for {spec.key!r}: {exc}"
                ) from exc
            conversions[spec.key] = {
                "png": png_bytes,
                "format": "png-gray8",
                "width": width,
                "height": height,
                "source_bytes": len(chunk_bytes),
                "source_sha256": actual_sha,
                "staged_sha256": _sha256_bytes(png_bytes),
                "staged_bytes": len(png_bytes),
            }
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
    deferred_count = 0
    for spec, source, src_path, actual_sha, size_bytes, embedded_family in verified:
        dst_path: Path | None = None
        staged_rel: str | None = None
        conversion = conversions.get(spec.key)
        if src_path is not None:
            rel_inside_staged = _safe_staged_rel(
                spec, src_path, converted=conversion is not None
            )
            dst_path = staged_root / rel_inside_staged
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            if conversion is not None:
                dst_path.write_bytes(conversion["png"])
                converted_count += 1
            else:
                shutil.copy2(src_path, dst_path)
            staged_rel = str(Path("staged") / rel_inside_staged)
            if source == "override":
                override_count += 1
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
                conversion["staged_sha256"]
                if conversion is not None
                else (actual_sha if src_path is not None else None)
            ),
            "baseline_sha256": spec.payload_sha256 or None,
            "bytes": size_bytes,
        }
        if conversion is not None:
            entry["converted"] = True
            entry["conversion"] = {
                "format": conversion["format"],
                "width": conversion["width"],
                "height": conversion["height"],
                "source_bytes": conversion["source_bytes"],
                "source_sha256": conversion["source_sha256"],
                "staged_bytes": conversion["staged_bytes"],
            }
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
        "staged_files": baseline_count + override_count,
        "baseline_count": baseline_count,
        "override_count": override_count,
        "structural_count": structural_count,
        "converted_count": converted_count,
        "deferred_count": deferred_count,
        "entries": entries,
    }
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt
