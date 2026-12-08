"""CPU-only OCR engine for the Madden pilot (0 GPU VRAM).

Uses RapidOCR (PP-OCRv5 mobile detection + English PP-OCRv5 mobile recognition) over
ONNXRuntime CPUExecutionProvider with angle classification disabled, capped detection max side
length, and bounded intra-op threads. Output matches ``win_agent.py``'s ``(lines, words)``
contract (``{"text", "box": [x, y, w, h], "line": index}`` in original image coordinates).

The engine is lazy-loaded so importing this module has zero runtime cost and never requires
``rapidocr`` until ``ocr_path`` / ``ocr_image`` / ``ocr_bgr`` is called. Optional dependency:
``rapidocr>=3.0.0`` (with ``onnxruntime``; not ``rapidocr-onnxruntime``).

    python3 -m tools.madden_pilot.cpu_ocr path/to/frame.png
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any

DEFAULT_MAX_WIDTH = 1440
DEFAULT_LIMIT_SIDE_LEN = 1440
DEFAULT_THREADS = 8

_ENGINES: dict[tuple[int, int], Any] = {}


def ocr_engine(threads: int = DEFAULT_THREADS, limit_side_len: int = DEFAULT_LIMIT_SIDE_LEN):
    """Cached CPU-only RapidOCR PP-OCRv5 instance (0 GPU VRAM), keyed by ``(threads, limit_side_len)``."""
    key = (int(threads), int(limit_side_len))
    engine = _ENGINES.get(key)
    if engine is None:
        from rapidocr import EngineType, LangRec, ModelType, OCRVersion, RapidOCR

        prior_cuda = os.environ.get("CUDA_VISIBLE_DEVICES")
        prior_ort = os.environ.get("ORT_LOGGING_LEVEL")
        os.environ.setdefault("CUDA_VISIBLE_DEVICES", "")
        os.environ.setdefault("ORT_LOGGING_LEVEL", "3")
        try:
            engine = RapidOCR(params={
                "Global.use_cls": False,
                "EngineConfig.onnxruntime.intra_op_num_threads": key[0],
                "Det.engine_type": EngineType.ONNXRUNTIME,
                "Det.ocr_version": OCRVersion.PPOCRV5,
                "Det.model_type": ModelType.MOBILE,
                "Det.limit_side_len": key[1],
                "Det.limit_type": "max",
                "Rec.engine_type": EngineType.ONNXRUNTIME,
                "Rec.ocr_version": OCRVersion.PPOCRV5,
                "Rec.lang_type": LangRec.EN,
                "Rec.model_type": ModelType.MOBILE,
            })
        except BaseException:
            if prior_cuda is None:
                os.environ.pop("CUDA_VISIBLE_DEVICES", None)
            if prior_ort is None:
                os.environ.pop("ORT_LOGGING_LEVEL", None)
            raise
        _ENGINES[key] = engine
    return engine


def _poly_to_box(poly, sx: float = 1.0, sy: float = 1.0) -> list[int]:
    xs = [float(p[0]) * sx for p in poly]
    ys = [float(p[1]) * sy for p in poly]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    return [round(x0), round(y0), max(1, round(x1 - x0)), max(1, round(y1 - y0))]


def _split_line_words(text: str, box: list[int], line_idx: int) -> list[dict]:
    parts = list(re.finditer(r"\S+", text))
    if not parts:
        return []
    n = max(1, len(text))
    x0, y0, w, h = box
    out = []
    for match in parts:
        wx = round(x0 + w * (match.start() / n))
        ww = max(1, round(w * ((match.end() - match.start()) / n)))
        out.append({"text": match.group(0), "box": [wx, y0, ww, h], "line": line_idx})
    return out


def _union_box(boxes: list[list[int]]) -> list[int]:
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[0] + b[2] for b in boxes)
    y1 = max(b[1] + b[3] for b in boxes)
    return [x0, y0, max(1, x1 - x0), max(1, y1 - y0)]


def _align_word_results(line_txt: str, line_words: Any, li: int, sx: float, sy: float) -> list[dict] | None:
    """Rejoin RapidOCR sub-word ``word_results`` fragments (e.g. ``FR A N C HISE``) into whole tokens."""
    tokens = line_txt.split()
    if not tokens or not line_words:
        return None
    items = [(str(item[0]), _poly_to_box(item[2], sx, sy)) for item in line_words]
    if len(tokens) == 1 and len(items) > 1:
        joined = "".join(t.replace(" ", "") for t, _ in items)
        if joined == tokens[0]:
            return [{"text": tokens[0], "box": _union_box([b for _, b in items]), "line": li}]
    if len(items) > len(tokens):
        out: list[dict] = []
        idx = 0
        for tok in tokens:
            acc = ""
            boxes: list[list[int]] = []
            while idx < len(items) and len(acc) < len(tok):
                part = items[idx][0].replace(" ", "")
                if not part:
                    idx += 1
                    continue
                acc += part
                boxes.append(items[idx][1])
                idx += 1
            if acc != tok or not boxes:
                return None
            out.append({"text": tok, "box": _union_box(boxes), "line": li})
        if idx == len(items):
            return out
    return None


def rapid_result_to_words(out: Any, sx: float = 1.0, sy: float = 1.0) -> tuple[list[str], list[dict]]:
    """Convert a RapidOCR output object into ``win_agent``'s ``(lines, words)`` shape."""
    raw_txts = getattr(out, "txts", None)
    raw_boxes = getattr(out, "boxes", None)
    txts = list(raw_txts) if raw_txts is not None else []
    boxes = list(raw_boxes) if raw_boxes is not None else []
    wres = getattr(out, "word_results", None)

    lines = [str(t) for t in txts]
    words: list[dict] = []
    if wres is not None and len(wres) == len(txts):
        for li, (line_txt, line_words) in enumerate(zip(txts, wres)):
            line_box = _poly_to_box(boxes[li], sx, sy) if li < len(boxes) else None
            if line_words:
                aligned = _align_word_results(str(line_txt), line_words, li, sx, sy)
                if aligned is not None:
                    line_out = aligned
                else:
                    line_out = []
                    for item in line_words:
                        wtxt, poly = str(item[0]), item[2]
                        line_out.extend(_split_line_words(wtxt, _poly_to_box(poly, sx, sy), li))
                if line_box is not None and any(
                    not (
                        line_box[0] - 4 <= w["box"][0] + w["box"][2] / 2.0 <= line_box[0] + line_box[2] + 4
                        and line_box[1] - 4 <= w["box"][1] + w["box"][3] / 2.0 <= line_box[1] + line_box[3] + 4
                    )
                    for w in line_out
                ):
                    line_out = _split_line_words(str(line_txt).strip(), line_box, li)
                words.extend(line_out)
            else:
                b = line_box if line_box is not None else [0, 0, 1, 1]
                words.extend(_split_line_words(str(line_txt), b, li))
    else:
        for li, line_txt in enumerate(txts):
            b = _poly_to_box(boxes[li], sx, sy) if li < len(boxes) else [0, 0, 1, 1]
            words.extend(_split_line_words(str(line_txt), b, li))
    return lines, words


def ocr_bgr(img_bgr, max_width: int = DEFAULT_MAX_WIDTH) -> tuple[list[str], list[dict]]:
    """OCR a BGR OpenCV image on CPU, scaling boxes back to original pixel coordinates."""
    import cv2

    h, w = img_bgr.shape[:2]
    if max_width and w > max_width:
        nh = max(1, round(h * (max_width / w)))
        resized = cv2.resize(img_bgr, (max_width, nh), interpolation=cv2.INTER_AREA)
        sx, sy = w / float(max_width), h / float(nh)
    else:
        resized = img_bgr
        sx, sy = 1.0, 1.0
    out = ocr_engine()(resized, use_cls=False, return_word_box=True)
    return rapid_result_to_words(out, sx, sy)


def ocr_image(image, max_width: int = DEFAULT_MAX_WIDTH) -> tuple[list[str], list[dict]]:
    """OCR an in-memory PIL RGB/RGBA image on CPU."""
    import cv2
    import numpy as np

    rgb = np.asarray(image.convert("RGB"))
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    return ocr_bgr(bgr, max_width=max_width)


def ocr_path(path: str | os.PathLike, max_width: int = DEFAULT_MAX_WIDTH) -> tuple[list[str], list[dict]]:
    """OCR a PNG/image file on CPU."""
    import cv2

    img = cv2.imread(str(path))
    if img is None:
        raise FileNotFoundError(f"could not read image: {path}")
    return ocr_bgr(img, max_width=max_width)


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json

    ap = argparse.ArgumentParser(description="Run CPU-only RapidOCR PP-OCRv5 on an offline PNG.")
    ap.add_argument("png", type=Path)
    ap.add_argument("--max-width", type=int, default=DEFAULT_MAX_WIDTH)
    args = ap.parse_args(argv)

    t0 = time.perf_counter()
    lines, words = ocr_path(args.png, max_width=args.max_width)
    ms = round((time.perf_counter() - t0) * 1000.0, 1)
    print(json.dumps({"png": str(args.png), "ms": ms, "lines": lines, "n_words": len(words)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
