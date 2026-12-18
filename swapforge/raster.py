"""Pure-stdlib RGB raster and PNG codec for SwapForge core.

The image pipeline, mock backend, restore, composite and QA modules must work
with Python's standard library only. The local InsightFace backend imports its
optional dependencies lazily and converts to/from this simple RGB buffer.

PNG support is the 8-bit non-interlaced subset used by the fixture and the
common generated assets: colour types 0 (grey), 2 (RGB), 4 (grey+alpha) and 6
(RGBA); alpha is dropped because SwapForge's W2 output is opaque RGB. All PNG
filter types are supported so the decoder reads ordinary photos.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import Iterable, Optional

from swapforge.errors import ImageDecodeError

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


class Image:
    """An RGB image with row-major 3-byte pixels."""

    __slots__ = ("width", "height", "pixels")

    def __init__(self, width: int, height: int,
                 pixels: Optional[bytes | bytearray | memoryview] = None):
        width = int(width)
        height = int(height)
        if width <= 0 or height <= 0:
            raise ValueError(f"image dimensions must be positive: {width}x{height}")
        expected = width * height * 3
        if pixels is None:
            buf = bytearray(expected)
        else:
            buf = bytearray(pixels)
            if len(buf) != expected:
                raise ValueError(
                    f"pixel buffer is {len(buf)} bytes; expected {expected} "
                    f"for {width}x{height} RGB")
        self.width = width
        self.height = height
        self.pixels = buf

    def copy(self) -> "Image":
        return Image(self.width, self.height, self.pixels)

    def get_pixel(self, x: int, y: int) -> tuple[int, int, int]:
        idx = (y * self.width + x) * 3
        p = self.pixels
        return p[idx], p[idx + 1], p[idx + 2]

    def set_pixel(self, x: int, y: int, r: int, g: int, b: int) -> None:
        idx = (y * self.width + x) * 3
        p = self.pixels
        p[idx] = max(0, min(255, int(r)))
        p[idx + 1] = max(0, min(255, int(g)))
        p[idx + 2] = max(0, min(255, int(b)))

    def crop(self, x: int, y: int, w: int, h: int) -> "Image":
        x = int(x)
        y = int(y)
        w = int(w)
        h = int(h)
        if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > self.width or y + h > self.height:
            raise ValueError(
                f"crop ({x},{y},{w},{h}) outside {self.width}x{self.height}")
        out = bytearray(w * h * 3)
        src = self.pixels
        row_bytes = w * 3
        src_stride = self.width * 3
        for row in range(h):
            src_start = ((y + row) * src_stride) + x * 3
            out[row * row_bytes:(row + 1) * row_bytes] = \
                src[src_start:src_start + row_bytes]
        return Image(w, h, out)

    def resize(self, width: int, height: int) -> "Image":
        """Bilinear resize to ``width`` x ``height`` (pure stdlib)."""
        width = int(width)
        height = int(height)
        if width <= 0 or height <= 0:
            raise ValueError("resize dimensions must be positive")
        if width == self.width and height == self.height:
            return self.copy()
        sw, sh = self.width, self.height
        src = self.pixels
        out = bytearray(width * height * 3)
        scale_x = sw / width
        scale_y = sh / height
        x_steps = []
        for dx in range(width):
            sx = (dx + 0.5) * scale_x - 0.5
            if sx < 0:
                sx = 0.0
            if sx > sw - 1:
                sx = float(sw - 1)
            x0 = int(sx)
            x1 = x0 + 1 if x0 + 1 < sw else x0
            fx = sx - x0
            x_steps.append((x0, x1, fx))
        for dy in range(height):
            sy = (dy + 0.5) * scale_y - 0.5
            if sy < 0:
                sy = 0.0
            if sy > sh - 1:
                sy = float(sh - 1)
            y0 = int(sy)
            y1 = y0 + 1 if y0 + 1 < sh else y0
            fy = sy - y0
            row0 = y0 * sw * 3
            row1 = y1 * sw * 3
            dest = dy * width * 3
            for dx, (x0, x1, fx) in enumerate(x_steps):
                i00 = row0 + x0 * 3
                i10 = row0 + x1 * 3
                i01 = row1 + x0 * 3
                i11 = row1 + x1 * 3
                w00 = (1.0 - fx) * (1.0 - fy)
                w10 = fx * (1.0 - fy)
                w01 = (1.0 - fx) * fy
                w11 = fx * fy
                for c in range(3):
                    value = (src[i00 + c] * w00 + src[i10 + c] * w10 +
                             src[i01 + c] * w01 + src[i11 + c] * w11)
                    out[dest] = int(value + 0.5)
                    dest += 1
        return Image(width, height, out)

    def luma(self, x: int, y: int) -> float:
        r, g, b = self.get_pixel(x, y)
        return 0.299 * r + 0.587 * g + 0.114 * b

    def to_bytes(self) -> bytes:
        return bytes(self.pixels)


def _chunk(kind: bytes, data: bytes) -> bytes:
    return (struct.pack(">I", len(data)) + kind + data +
            struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))


def encode_png(image: Image, *, level: int = 6,
               alpha: Optional[bytes] = None) -> bytes:
    """Encode a deterministic RGB or straight-alpha RGBA PNG."""
    w, h = image.width, image.height
    src = image.pixels
    if alpha is not None:
        if len(alpha) != w * h:
            raise ValueError("alpha plane size does not match image")
        rgba = bytearray(w * h * 4)
        rgba[0::4], rgba[1::4], rgba[2::4] = src[0::3], src[1::3], src[2::3]
        rgba[3::4] = alpha
        src = rgba
    stride = w * (4 if alpha is not None else 3)
    raw = bytearray((stride + 1) * h)
    pos = 0
    for y in range(h):
        raw[pos] = 0  # filter: None
        pos += 1
        raw[pos:pos + stride] = src[y * stride:(y + 1) * stride]
        pos += stride
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6 if alpha is not None else 2, 0, 0, 0)
    return (PNG_MAGIC +
            _chunk(b"IHDR", ihdr) +
            _chunk(b"IDAT", zlib.compress(bytes(raw), level)) +
            _chunk(b"IEND", b""))


def write_png(image: Image, path: str | Path, *,
              alpha: Optional[bytes] = None) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(encode_png(image, alpha=alpha))
    tmp.replace(target)
    return target


def _decode_png_full(data: bytes) -> tuple[Image, Optional[bytes]]:
    """Decode an 8-bit non-interlaced PNG into RGB plus optional alpha bytes."""
    if not data.startswith(PNG_MAGIC):
        raise ImageDecodeError("not a PNG file (bad signature)")
    pos = len(PNG_MAGIC)
    width = height = 0
    bit_depth = color_type = interlace = None
    idat = bytearray()
    transparency = None
    seen_ihdr = False
    seen_iend = False
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        kind = data[pos + 4:pos + 8]
        start = pos + 8
        end = start + length
        if end + 4 > len(data):
            raise ImageDecodeError("truncated PNG chunk")
        payload = data[start:end]
        pos = end + 4
        if kind == b"IHDR":
            if length != 13:
                raise ImageDecodeError("malformed IHDR chunk")
            width, height, bit_depth, color_type, comp, flt, interlace = \
                struct.unpack(">IIBBBBB", payload)
            seen_ihdr = True
        elif kind == b"tRNS":
            transparency = payload
        elif kind == b"IDAT":
            idat.extend(payload)
        elif kind == b"IEND":
            seen_iend = True
            break
        # Other ancillary chunks are ignored.
    if not seen_ihdr or not seen_iend:
        raise ImageDecodeError("PNG missing IHDR or IEND")
    if width <= 0 or height <= 0:
        raise ImageDecodeError("PNG has invalid dimensions")
    if bit_depth != 8:
        raise ImageDecodeError(f"unsupported PNG bit depth {bit_depth} (only 8)")
    if interlace != 0:
        raise ImageDecodeError("interlaced PNG is not supported")
    channels_by_type = {0: 1, 2: 3, 4: 2, 6: 4}
    if color_type not in channels_by_type:
        raise ImageDecodeError(f"unsupported PNG colour type {color_type}")
    channels = channels_by_type[color_type]
    try:
        raw = zlib.decompress(bytes(idat))
    except zlib.error as exc:
        raise ImageDecodeError(f"PNG IDAT does not decompress: {exc}") from exc
    row_bytes = width * channels
    stride = row_bytes + 1
    if len(raw) < stride * height:
        raise ImageDecodeError("PNG pixel data is truncated")

    rgb = bytearray(width * height * 3)
    alpha: Optional[bytearray] = (
        bytearray(width * height) if color_type in (4, 6) else None)
    prev = bytearray(row_bytes)
    off = 0
    for y in range(height):
        ftype = raw[off]
        off += 1
        row = bytearray(raw[off:off + row_bytes])
        off += row_bytes
        if ftype == 0:
            pass
        elif ftype == 1:
            for i in range(channels, row_bytes):
                row[i] = (row[i] + row[i - channels]) & 0xFF
        elif ftype == 2:
            for i in range(row_bytes):
                row[i] = (row[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(row_bytes):
                left = row[i - channels] if i >= channels else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(row_bytes):
                left = row[i - channels] if i >= channels else 0
                up = prev[i]
                up_left = prev[i - channels] if i >= channels else 0
                row[i] = (row[i] + _paeth(left, up, up_left)) & 0xFF
        else:
            raise ImageDecodeError(f"unsupported PNG filter type {ftype}")
        base = y * width * 3
        abase = y * width
        if color_type == 2:
            rgb[base:base + width * 3] = row
        elif color_type == 6:
            rgb[base:base + width * 3:3] = row[0::4]
            rgb[base + 1:base + width * 3:3] = row[1::4]
            rgb[base + 2:base + width * 3:3] = row[2::4]
            if alpha is not None:
                alpha[abase:abase + width] = row[3::4]
        elif color_type == 0:
            rgb[base:base + width * 3:3] = row
            rgb[base + 1:base + width * 3:3] = row
            rgb[base + 2:base + width * 3:3] = row
        elif color_type == 4:
            grey = row[0::2]
            rgb[base:base + width * 3:3] = grey
            rgb[base + 1:base + width * 3:3] = grey
            rgb[base + 2:base + width * 3:3] = grey
            if alpha is not None:
                alpha[abase:abase + width] = row[1::2]
        prev = row
    if transparency is not None and color_type in (0, 2):
        key_size = 2 if color_type == 0 else 6
        if len(transparency) != key_size:
            raise ImageDecodeError("malformed PNG transparency key")
        key = struct.unpack(">H" if color_type == 0 else ">HHH", transparency)
        if color_type == 0:
            key *= 3
        alpha = bytes(0 if tuple(rgb[i:i + 3]) == key else 255
                      for i in range(0, len(rgb), 3))
    return Image(width, height, rgb), (bytes(alpha) if alpha is not None else None)


def decode_png(data: bytes) -> Image:
    """Decode an 8-bit non-interlaced PNG into an RGB ``Image``."""
    image, _ = _decode_png_full(data)
    return image


def decode_png_rgba(data: bytes) -> tuple[Image, Optional[bytes]]:
    """Decode a PNG into RGB plus its alpha channel bytes when present."""
    return _decode_png_full(data)


def read_png_rgba(path: str | Path) -> tuple[Image, Optional[bytes]]:
    target = Path(path)
    try:
        data = target.read_bytes()
    except OSError as exc:
        raise ImageDecodeError(f"cannot read {target}: {exc}") from exc
    return decode_png_rgba(data)


def read_png(path: str | Path) -> Image:
    target = Path(path)
    try:
        data = target.read_bytes()
    except OSError as exc:
        raise ImageDecodeError(f"cannot read {target}: {exc}") from exc
    return decode_png(data)


def png_header_size(path: str | Path) -> tuple[int, int]:
    data = Path(path).read_bytes()[:24]
    if not data.startswith(PNG_MAGIC) or len(data) < 24:
        raise ImageDecodeError(f"{path} is not a PNG")
    return struct.unpack(">II", data[16:24])


def grayscale_matrix(image: Image, width: int, height: int) -> list[list[float]]:
    """Resize to ``width`` x ``height`` and return a luma matrix."""
    small = image.resize(width, height)
    rows: list[list[float]] = []
    px = small.pixels
    w = small.width
    for y in range(height):
        base = y * w * 3
        row = []
        for x in range(w):
            i = base + x * 3
            row.append(0.299 * px[i] + 0.587 * px[i + 1] + 0.114 * px[i + 2])
        rows.append(row)
    return rows


__all__ = [
    "PNG_MAGIC",
    "Image",
    "encode_png",
    "decode_png",
    "decode_png_rgba",
    "write_png",
    "read_png",
    "read_png_rgba",
    "png_header_size",
    "grayscale_matrix",
]
