"""Frame fingerprints: is the picture the same as a moment ago, without OCR.

Most of a steering loop asks one question — *has the screen changed?* — to know whether a play
ended, a menu opened or a cut-scene is still running. Answering it with Windows OCR costs about a
second a frame and can return nothing at all (empty OCR frames stopped `watch-game --to halftime`
twice on 2026-11-13); answering it with a 64-bit average hash of the client area costs a resize.

`average_hash` is the classic aHash: downscale to 8×8 greyscale, compare each pixel with the mean,
emit one bit each. It survives compression noise, ignores small text changes, and is stable across
two grabs of a still screen — which is exactly the "same picture?" question. `distance` is the
Hamming distance; `changed` is the yes/no a loop wants.

Nothing here touches the screen, a key or the model; `win_agent look --hash` calls it under Windows
Python and the pilot compares the strings it gets back.
"""
from __future__ import annotations

HASH_SIZE = 8                  # 8x8 = 64 bits, one hex character per 4 bits
CHANGED_THRESHOLD = 6          # bits: below this, compression noise and a ticking clock are not "a new screen"


def average_hash(image, size: int = HASH_SIZE) -> str:
    """The 64-bit average hash of a PIL image as hex (16 characters)."""
    small = image.convert("L").resize((size, size))
    pixels = list(small.getdata())
    mean = sum(pixels) / len(pixels)
    bits = "".join("1" if p > mean else "0" for p in pixels)
    width = (len(bits) + 3) // 4
    return f"{int(bits, 2):0{width}x}"


def distance(a: str, b: str) -> int:
    """Hamming distance between two hashes (different lengths compare their common prefix)."""
    if not a or not b:
        raise ValueError("two hashes are needed")
    top = min(len(a), len(b))
    return bin(int(a[:top], 16) ^ int(b[:top], 16)).count("1")


def changed(before: str, after: str, threshold: int = CHANGED_THRESHOLD) -> bool:
    """True when the picture is a different one (`threshold` bits of Hamming distance)."""
    return distance(before, after) > int(threshold)


def stable(hashes, threshold: int = CHANGED_THRESHOLD) -> bool:
    """True when every hash in `hashes` is within `threshold` of the first — the screen is still."""
    hashes = [h for h in hashes if h]
    if len(hashes) < 2:
        return bool(hashes)
    return all(distance(hashes[0], h) <= int(threshold) for h in hashes[1:])
