"""Frostbite CAS-record and Texture RES decode helpers for presentation staging.

Offline-only, pure Python for the codecs the repo owns (``0x00`` stored blocks and
``0x02`` zlib blocks). Oodle blocks (``0x11``/``0x15``/``0x19``) are not decrypted
or reimplemented here: they consume a **pinned decoded fixture** produced once with
the game's own ``oo2core_9_win64.dll`` (``OodleLZ_Decompress``, the normal
14-argument ABI used by ``MmcHarness.CasRecord``), or an injected decoder callback
for tests. Unsupported codecs fail explicitly rather than writing raw bytes.

The 184-byte Texture RES descriptor layout follows ``FrostySdk.Resources.Texture.Read``
at the Madden 27 profile version (12): width/height at ``0x16``/``0x18``, render
format id at ``0x0c`` (``FrostySdk.Ebx.RenderFormat``), mip count at ``0x1e``,
chunk GUID at ``0x28..0x38``, 15 mip-size words at ``0x38`` and chunk size at
``0x74``. ``build_dds_data`` turns the descriptor + chunk bytes into a
format-preserving DX10 DDS accepted by ``import-texture``.
"""

from __future__ import annotations

import struct
import uuid
import zlib
from typing import Any, Callable

CAS_MAX_BLOCK_SIZE = 32 * 1024 * 1024


class TextureCodecError(RuntimeError):
    """Raised when a CAS record or Texture RES descriptor cannot be decoded."""


# FrostySdk.Ebx.RenderFormat ids seen in the retained assets, mapped to the DXGI
# DX10 format and 4x4 block size. Block-compressed formats use ceil(w/4)*ceil(h/4)
# blocks per mip level.
TEXTURE_FORMATS: dict[int, dict[str, Any]] = {
    54: {"name": "BC1_UNORM", "dxgi": 71, "block_bytes": 8, "compressed": True},
    55: {"name": "BC1_SRGB", "dxgi": 72, "block_bytes": 8, "compressed": True},
    56: {"name": "BC1A_UNORM", "dxgi": 71, "block_bytes": 8, "compressed": True},
    57: {"name": "BC1A_SRGB", "dxgi": 72, "block_bytes": 8, "compressed": True},
    58: {"name": "BC2_UNORM", "dxgi": 74, "block_bytes": 16, "compressed": True},
    59: {"name": "BC2_SRGB", "dxgi": 75, "block_bytes": 16, "compressed": True},
    60: {"name": "BC3_UNORM", "dxgi": 77, "block_bytes": 16, "compressed": True},
    61: {"name": "BC3_SRGB", "dxgi": 78, "block_bytes": 16, "compressed": True},
    62: {"name": "BC4_UNORM", "dxgi": 80, "block_bytes": 8, "compressed": True},
    63: {"name": "BC5_UNORM", "dxgi": 83, "block_bytes": 16, "compressed": True},
    64: {"name": "BC6U_FLOAT", "dxgi": 95, "block_bytes": 16, "compressed": True},
    65: {"name": "BC6S_FLOAT", "dxgi": 96, "block_bytes": 16, "compressed": True},
    66: {"name": "BC7_UNORM", "dxgi": 98, "block_bytes": 16, "compressed": True},
    67: {"name": "BC7_SRGB", "dxgi": 99, "block_bytes": 16, "compressed": True},
}

RES_DESCRIPTOR_BYTES = 184
_RES_CHUNK_SIZE_OFFSET = 0x74
_RES_MIP_SIZES_OFFSET = 0x38


def parse_cas_record(data: bytes) -> dict[str, Any]:
    """Parse a Frostbite CAS record into block descriptors without decompressing.

    Block headers are 8-byte big-endian words: ``u32`` decompressed size (low 24
    bits), ``u16`` code where bits 15..8 masked ``0x7F`` are the codec and bits
    3..0 are the compressed size's high nibble, then the low 16 bits of the
    compressed size. Bodies immediately follow each header.
    """
    if not isinstance(data, (bytes, bytearray)) or len(data) == 0:
        raise TextureCodecError("empty CAS record")
    raw = bytes(data)
    offset = 0
    blocks: list[dict[str, Any]] = []
    codecs: list[str] = []
    while offset < len(raw):
        if len(raw) - offset < 8:
            raise TextureCodecError(f"truncated CAS block header at offset {offset}")
        word = struct.unpack_from(">I", raw, offset)[0]
        size = word & 0x00FFFFFF
        code = struct.unpack_from(">H", raw, offset + 4)[0]
        codec = (code >> 8) & 0x7F
        extra = code & 0x0F
        compressed_size = ((raw[offset + 6] << 8) | raw[offset + 7]) + (extra << 16)
        offset += 8
        if size <= 0 or size > CAS_MAX_BLOCK_SIZE:
            raise TextureCodecError(
                f"invalid CAS block size {size} at block {len(blocks)}"
            )
        if compressed_size <= 0 or offset + compressed_size > len(raw):
            raise TextureCodecError(
                f"invalid or truncated CAS block data at block {len(blocks)} "
                f"(needs {compressed_size} B, {len(raw) - offset} B remain)"
            )
        body = raw[offset : offset + compressed_size]
        offset += compressed_size
        blocks.append(
            {
                "index": len(blocks),
                "codec": codec,
                "codec_hex": f"0x{codec:02X}",
                "compressed_bytes": compressed_size,
                "decoded_bytes": size,
                "body": body,
            }
        )
        codecs.append(f"0x{codec:02X}")
    return {
        "blocks": blocks,
        "codecs": codecs,
        "decoded_bytes": sum(int(b["decoded_bytes"]) for b in blocks),
    }


def _decode_zlib_block(body: bytes, size: int, index: int) -> bytes:
    if len(body) < 6:
        raise TextureCodecError(f"zlib CAS block {index} is too short")
    try:
        decoded = zlib.decompress(body[2:-4], -15)
    except zlib.error as exc:
        raise TextureCodecError(f"zlib CAS block {index} failed: {exc}") from exc
    if len(decoded) != size:
        raise TextureCodecError(
            f"zlib CAS block {index} decoded {len(decoded)} B, expected {size} B"
        )
    return decoded


def decode_cas_record(
    data: bytes,
    *,
    oodle_payload: bytes | None = None,
    oodle_decoder: Callable[[bytes, int, int], bytes] | None = None,
    verify_fixture_blocks: bool = True,
) -> tuple[bytes, dict[str, Any]]:
    """Decode a CAS record to its logical payload and return ``(payload, info)``.

    ``0x00`` stored and ``0x02`` zlib blocks decode directly. Oodle blocks
    (``0x11``/``0x15``/``0x19``) use ``oodle_decoder(body, size, codec)`` when
    supplied, else slices from ``oodle_payload`` (a pre-decoded fixture whose
    length must equal the record's total decoded size). With neither, an Oodle
    block fails explicitly.
    """
    parsed = parse_cas_record(data)
    blocks = parsed["blocks"]
    total = int(parsed["decoded_bytes"])
    fixture = bytes(oodle_payload) if oodle_payload is not None else None
    if fixture is not None and len(fixture) != total:
        raise TextureCodecError(
            f"decoded CAS fixture is {len(fixture)} B; record blocks declare {total} B"
        )
    out = bytearray()
    offset = 0
    for block in blocks:
        index = int(block["index"])
        codec = int(block["codec"])
        size = int(block["decoded_bytes"])
        body = bytes(block["body"])
        fixture_slice = fixture[offset : offset + size] if fixture is not None else None
        if codec == 0x00:
            if len(body) != size:
                raise TextureCodecError(
                    f"stored CAS block {index} size mismatch: header {size}, data {len(body)}"
                )
            decoded = body
            if fixture_slice is not None and verify_fixture_blocks and fixture_slice != decoded:
                raise TextureCodecError(
                    f"decoded CAS fixture disagrees with stored block {index}"
                )
        elif codec == 0x02:
            decoded = _decode_zlib_block(body, size, index)
            if fixture_slice is not None and verify_fixture_blocks and fixture_slice != decoded:
                raise TextureCodecError(
                    f"decoded CAS fixture disagrees with zlib block {index}"
                )
        elif codec in (0x11, 0x15, 0x19):
            if oodle_decoder is not None:
                decoded = oodle_decoder(body, size, codec)
                if not isinstance(decoded, (bytes, bytearray)) or len(decoded) != size:
                    raise TextureCodecError(
                        f"Oodle decoder returned {None if decoded is None else len(decoded)} B "
                        f"for CAS block {index}, expected {size} B"
                    )
                decoded = bytes(decoded)
            elif fixture_slice is not None:
                if len(fixture_slice) != size:
                    raise TextureCodecError(
                        f"decoded CAS fixture has {len(fixture_slice)} B for Oodle block {index}, "
                        f"expected {size} B"
                    )
                decoded = fixture_slice
            else:
                raise TextureCodecError(
                    f"Oodle CAS block {index} (codec 0x{codec:02X}) needs the game's "
                    "oo2core_9_win64.dll or a pinned decoded fixture "
                    "(decoded_payload_rel/decoded_payload_sha256)"
                )
        elif codec == 0x0F:
            raise TextureCodecError(
                f"unsupported CAS block codec 0x0F (zstd) at block {index}"
            )
        else:
            raise TextureCodecError(
                f"unsupported CAS block codec 0x{codec:02X} at block {index}"
            )
        if len(decoded) != size:
            raise TextureCodecError(
                f"CAS block {index} decoded {len(decoded)} B, expected {size} B"
            )
        out.extend(decoded)
        offset += size
    info = {
        "blocks": len(blocks),
        "codecs": list(parsed["codecs"]),
        "block_list": [
            {
                "index": int(b["index"]),
                "codec": str(b["codec_hex"]),
                "compressed_bytes": int(b["compressed_bytes"]),
                "decoded_bytes": int(b["decoded_bytes"]),
            }
            for b in blocks
        ],
        "decoded_bytes": total,
    }
    return bytes(out), info


def texture_res_info(data: bytes) -> dict[str, Any]:
    """Parse a 184-byte Frostbite Texture RES descriptor into its meaningful fields."""
    if not isinstance(data, (bytes, bytearray)) or len(data) != RES_DESCRIPTOR_BYTES:
        raise TextureCodecError(
            f"Texture RES descriptor must be {RES_DESCRIPTOR_BYTES} B, "
            f"got {len(data) if isinstance(data, (bytes, bytearray)) else type(data).__name__}"
        )
    raw = bytes(data)
    pixel_format = struct.unpack_from("<i", raw, 0x0C)[0]
    flags = struct.unpack_from("<H", raw, 0x14)[0]
    width = struct.unpack_from("<H", raw, 0x16)[0]
    height = struct.unpack_from("<H", raw, 0x18)[0]
    depth = struct.unpack_from("<H", raw, 0x1A)[0]
    slice_count = struct.unpack_from("<H", raw, 0x1C)[0]
    mip_count = raw[0x1E]
    first_mip = raw[0x1F]
    chunk_guid = str(uuid.UUID(bytes_le=raw[0x28:0x38]))
    mip_sizes = list(struct.unpack_from("<15I", raw, _RES_MIP_SIZES_OFFSET))
    chunk_size = struct.unpack_from("<I", raw, _RES_CHUNK_SIZE_OFFSET)[0]
    if width <= 0 or height <= 0 or width > 16384 or height > 16384:
        raise TextureCodecError(f"Texture RES has invalid dimensions {width}x{height}")
    if mip_count <= 0 or mip_count > 15:
        raise TextureCodecError(f"Texture RES has invalid mip count {mip_count}")
    return {
        "pixel_format": pixel_format,
        "flags": flags,
        "width": width,
        "height": height,
        "depth": depth,
        "slice_count": slice_count,
        "mip_count": mip_count,
        "first_mip": first_mip,
        "chunk_guid": chunk_guid,
        "mip_sizes": mip_sizes,
        "chunk_size": chunk_size,
    }


def texture_format_info(pixel_format: int) -> dict[str, Any]:
    """Return the mapped format record for a Frosty ``RenderFormat`` id."""
    info = TEXTURE_FORMATS.get(int(pixel_format))
    if info is None:
        raise TextureCodecError(
            f"unsupported Texture RES pixel format id {pixel_format!r}; supported: "
            + ", ".join(f"{k}={v['name']}" for k, v in sorted(TEXTURE_FORMATS.items()))
        )
    return dict(info)


def texture_mip_chain_bytes(width: int, height: int, mip_count: int, pixel_format: int) -> int:
    """Expected byte length of a compressed 2D texture's complete mip chain."""
    if width <= 0 or height <= 0 or mip_count <= 0 or mip_count > 15:
        raise TextureCodecError(
            f"invalid texture dims/mips {width}x{height} mips={mip_count}"
        )
    fmt = texture_format_info(pixel_format)
    block_bytes = int(fmt["block_bytes"])
    total = 0
    for level in range(int(mip_count)):
        lw = max(1, int(width) >> level)
        lh = max(1, int(height) >> level)
        blocks_x = max(1, (lw + 3) // 4)
        blocks_y = max(1, (lh + 3) // 4)
        total += blocks_x * blocks_y * block_bytes
    return total


def build_dds_data(
    width: int,
    height: int,
    mip_count: int,
    pixel_format: int,
    payload: bytes,
    *,
    depth: int = 0,
) -> bytes:
    """Wrap raw Frostbite texture chunk bytes in a matching DX10 DDS container.

    The output uses the texture's own DXGI format (``BC7_UNORM``, ``BC7_SRGB``,
    ``BC3_SRGB``, ...) and preserves every mip level byte-for-byte, so
    ``import-texture`` can accept the staged ``.dds`` as-is.
    """
    fmt = texture_format_info(pixel_format)
    raw_payload = bytes(payload)
    expected = texture_mip_chain_bytes(width, height, mip_count, pixel_format)
    if len(raw_payload) != expected:
        raise TextureCodecError(
            f"texture chunk for {width}x{height} mips={mip_count} {fmt['name']} is "
            f"{len(raw_payload)} B, expected {expected} B (complete mip chain)"
        )
    base_blocks_x = max(1, (int(width) + 3) // 4)
    base_blocks_y = max(1, (int(height) + 3) // 4)
    linear_size = base_blocks_x * base_blocks_y * int(fmt["block_bytes"])
    flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000
    if mip_count > 1:
        flags |= 0x20000

    header = bytearray(148)
    header[0:4] = b"DDS "
    struct.pack_into("<I", header, 4, 124)  # DDS_HEADER.dwSize
    struct.pack_into("<I", header, 8, flags)
    struct.pack_into("<I", header, 12, int(height))
    struct.pack_into("<I", header, 16, int(width))
    struct.pack_into("<I", header, 20, linear_size)
    struct.pack_into("<I", header, 24, int(depth))
    struct.pack_into("<I", header, 28, int(mip_count))
    # ddspf at file offset 76: dwSize, dwFlags=DDPF_FOURCC, dwFourCC=DX10
    struct.pack_into("<I", header, 76, 32)
    struct.pack_into("<I", header, 80, 0x4)
    header[84:88] = b"DX10"
    caps = 0x1000
    if mip_count > 1:
        caps |= 0x8 | 0x400000
    struct.pack_into("<I", header, 108, caps)
    # DDS_HEADER_DXT10 begins at offset 128
    struct.pack_into("<I", header, 128, int(fmt["dxgi"]))
    struct.pack_into("<I", header, 132, 3)  # D3D10_RESOURCE_DIMENSION_TEXTURE2D
    struct.pack_into("<I", header, 136, 0)
    struct.pack_into("<I", header, 140, 1)  # arraySize
    struct.pack_into("<I", header, 144, 0)  # miscFlags2
    return bytes(header) + raw_payload
