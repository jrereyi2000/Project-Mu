"""Choose the shipped Madden head a Mu player's AI headshot is painted onto (plan §2.3).

The order is the plan's, and each step can veto:

1. **Skin tone first, and never across a bucket.** A head asset reads `<tone>_<hair>_<facial>_<n>`
   (tone 1 lightest … 7 darkest) and that digit tracks `CharacterVisuals.skinTone` 1-8
   (pipeline/teleport_appearance.py:33-43, `HEAD_TO_BODY_SKIN_TONE` in
   pipeline/character_visuals.py:87). A headshot's tone bracket (`light`, `light-olive`,
   `medium tan`, `medium-deep brown`, `deep brown`) maps onto a fixed set of digits
   (`TONE_DIGITS`, teleport_appearance.py:40-42); a base outside that set is rejected, because the
   head texture and the body are tinted together and a cross-tone seam is the most visible failure.
2. **Base compatibility second.** Hair geometry is inherited from the base (plan S3), so a bearded
   base is rejected for a clean-shaven player; other hair/facial-hair mismatches lower the
   compatibility score, which decides the choice, because the base's own hair is the player's hair.
   The head-name codes are unconfirmed and only narrow the choice (teleport_appearance.py:30-33).
3. **Likeness of the head as it renders — the tie-breaker inside a compatibility rank (M-2466,
   2026-11-24; D33 Q2(c) as JR restated it in D101: "compatibility ranks ahead of likeness").**
   Among bases that already agree on base compatibility, the head is chosen by how much its *front
   render* looks like the photo:
   `likeness = RENDER_WEIGHT * render_cosine + SHAPE_WEIGHT * shape_score`. `render_cosine` is the
   ArcFace cosine between the photo and the head's unpainted `front.png` (`project.prepare_head`),
   `shape_score` a Procrustes fit of the photo's 68 landmarks to the render's. The calibration
   (`calibrate.py`) is why: a rendered EA scan matched its own player's real photo at rank 1 of 17
   every time (mean 0.49, strangers 0.02), and a painted head keeps looking like its donor (a render
   of another player's photo painted on a head scored 0.26 against the donor and 0.11 against the
   photo), so the donor's rendered face is most of the result and has to be chosen for it. Landmark
   shape alone is weak (own head ranked ~6th of 17), so it only refines.
   **A head that cannot be measured is `unknown`, never a likeness (M-2542 F1, JR's ruling
   "we should score it as unknown").** When the render has no detectable face the render term is
   missing, and shape alone is a different scale (0.43-0.9 against a real blend that tops out near
   0.4), so it is **not** blended in: that head's `likeness` is `None` with
   `likeness_reason: "no_face_detected"`, and it ranks after every measured head **inside its own
   compatibility rank**. A head with no
   front views is likewise `None` (`no_front_views`). The two cases are told apart on the record,
   because a silent null would be the same failure in a new place. **A run with no embedder at all**
   is a capability gap that hits every head equally: there the shape score is kept as its own
   measure (`likeness_measure: "shape_only"`, `likeness_reason: "no_embedder"`) and the reasons say
   it is a different measure, never a render likeness. **Compatibility comes first, though: the
   likeness only separates bases that agree on it.** The duplicable `LastFirst_<pgid>` heads carry
   no hair codes, so among those it is what decides; against a base whose hair actually matches the
   player, the matching base still wins however well the other renders.
4. **UV-sheet identity last, as a tie-breaker only (D33 Q2, option (c)).** A cosine between an ArcFace-family
   embedding of the headshot and of a *frontal crop* of each candidate's `_color` texture — the crop
   taken from the canonical UV landmarks (`base_heads.canonical_landmarks`) because the raw UV sheet
   is not a photo (plan §2.2). Measured, it carries no identity (M-1648 F2: mean -0.07 against the
   headshot), so it no longer ranks: it separates only two candidates that already agree on tone,
   compatibility and likeness, and the score itself is still recorded so the term can be measured
   later. The embedder is always injected (`embed(path) -> np.ndarray`); there is no model download and no
   network. With no embedder the render term cannot exist: shape alone ranks as the labelled
   `shape_only` measure when the landmarks are there, and with neither the order is tone,
   compatibility, asset name, and the reasons say so.

**No invented tone (D33 Q1, option (a)).** A head's tone comes from the roster (`tone_source:
"roster"`) or from a `gen_*` asset name the game itself ships (`tone_source: "asset_name"`); a head no
roster player owns stays `tone: null`, is never picked for a player who has a tone, and is flagged in
`qa.csv` when it is picked for a player who has none. A texture's brightness is not a tone.

The order inside a tone bucket is **base compatibility, then likeness, then the identity cosine**
(inside one bucket only), then the asset name ascending, so a re-run picks the same head. That is
D33 Q2(c) as written and as JR restated it in D101 ("compatibility ranks ahead of likeness"); the
likeness-first order of `199055b3` was reverted as `audit-c1` M-2542 F2, so it is not a regression
to be re-applied. Every rejected candidate is named in `reasons`,
with the reason, so a bad match is visible in the CSV (plan §2.3).
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import numpy as np

from . import base_heads

# --- tone, hair and facial-hair semantics ----------------------------------------------------------

# Headshot tone bracket -> head skin-tone digits (pipeline/teleport_appearance.py:40-42).
TONE_DIGITS: dict[str, tuple[int, ...]] = {
    "light": (1, 2),
    "light-olive": (3,),
    "medium tan": (4,),
    "medium-deep brown": (5, 6),
    "deep brown": (7,),
}
# Body skinTone 1-8 -> head tone: the map is 1:1 for 1-7 and body tone 8 has no head of its own, so
# it takes the darkest (pipeline/character_visuals.py:87 HEAD_TO_BODY_SKIN_TONE, plan §2.3 step 1).
BODY_TONE_MAX = 8
HEAD_TONE_MAX = 7
# Headshot facial hair -> base head facial-hair codes (teleport_appearance.py:43-48).
FACIAL_CODES: dict[str, set[str]] = {
    "clean-shaven": {"N"},
    "light stubble": {"S", "GS", "MS", "BMS"},
    "short trimmed beard": {"G", "M", "MG", "GM", "MB"},
    "full beard": {"B", "BD", "BM"},
}
# Head hair kind -> head hair-code letters (teleport_appearance.py:50 HAIR_LETTERS).
HAIR_LETTERS: dict[str, set[str]] = {"locs": {"T"}, "long": {"H"}, "short": {"B", "M"}, "bald": {"B"}}
BALD_STYLES = {"shaved bald head", "clean-shaved bald head"}


def _norm(value: str) -> str:
    """'medium-deep brown' / 'Medium-Deep  Brown' -> 'medium deep brown'."""
    return " ".join(str(value).strip().lower().replace("-", " ").split())


_TONE_BUCKETS: dict[str, tuple[int, ...]] = {_norm(name): digits for name, digits in TONE_DIGITS.items()}
_FACIAL_ALLOWED: dict[str, set[str]] = {_norm(name): codes for name, codes in FACIAL_CODES.items()}
_FACIAL_ALLOWED.update({"clean": {"N"}, "none": {"N"}, "shaved": {"N"}})


class FacescanMatchError(base_heads.FacescanError):
    """No base head can be chosen: a missing input, an empty library, or every candidate rejected.

    `reasons` carries the per-candidate rejections when there were candidates.
    """

    def __init__(self, message: str, reasons: Sequence[str] | None = None):
        super().__init__(message)
        self.reasons = list(reasons or [])


def hair_kind(hair: str | None) -> str | None:
    """'shoulder-length locs (black hair), slightly receding hairline' -> 'locs' (locs/long/short/bald).
    Mirrors pipeline/teleport_appearance.py:57-67; the four kinds are all the base head's hair codes
    can distinguish."""
    if not hair:
        return None
    style = str(hair).split(" (")[0].split(",")[0].strip().lower()
    if style in BALD_STYLES or style in HAIR_LETTERS:
        return style if style in HAIR_LETTERS else "bald"
    if any(word in style for word in ("locs", "braids", "twist", "cornrows")):
        return "locs"
    if any(word in style for word in
           ("shoulder-length", "shoulder length", "long", "bun", "ear-length", "medium-length", "mop")):
        return "long"
    return "short"


def _first(player: dict, keys: Sequence[str]) -> Any:
    for key in keys:
        if player.get(key) not in (None, ""):
            return player[key]
    return None


def player_tone(player: dict) -> tuple[tuple[int, ...] | None, str]:
    """(head tone digits allowed, a line for `reasons`) from the player's headshot/body tone."""
    tone = player.get("tone")
    if tone not in (None, ""):
        key = _norm(tone)
        if key in _TONE_BUCKETS:
            digits = _TONE_BUCKETS[key]
            return digits, f"tone: headshot bracket '{tone}' -> head digits {', '.join(map(str, digits))}"
        try:
            digit = int(tone)
        except (TypeError, ValueError):
            digit = None
        if digit is not None and 1 <= digit <= HEAD_TONE_MAX:
            return (digit,), f"tone: head digit {digit} -> head digit {digit}"

    digit = _first(player, ("head_tone", "headTone", "tone_digit"))
    if digit not in (None, ""):
        try:
            digit = int(digit)
        except (TypeError, ValueError):
            digit = None
        if digit is not None and 1 <= digit <= HEAD_TONE_MAX:
            return (digit,), f"tone: head digit {digit}"

    body = _first(player, ("skin_tone", "skinTone", "body_skin_tone", "bodySkinTone"))
    if body not in (None, ""):
        try:
            body = int(body)
        except (TypeError, ValueError):
            body = None
        if body is not None and 1 <= body <= BODY_TONE_MAX:
            head = min(body, HEAD_TONE_MAX)
            return (head,), f"tone: body skinTone {body} -> head digit {head}"

    return None, "tone: no skin tone on the player, tone not filtered"


def player_facial(player: dict) -> str | None:
    value = _first(player, ("facial_hair", "facialHair", "facial", "beard"))
    if value in (None, ""):
        return None
    return _norm(value)


def _base_hair_letters(value: Any) -> set[str] | None:
    """A base row's hair code ('BMH') or hair kind ('short') as letters."""
    if value in (None, ""):
        return None
    text = str(value).strip()
    if 1 <= len(text) <= 3 and text.isalpha():
        return set(text.upper())
    kind = hair_kind(text)
    return set(HAIR_LETTERS[kind]) if kind else None


def _facial_outcome(facial: str | None, base_code: Any) -> tuple[bool, float, str | None]:
    """(keep, score in 0-1, reason). The one hard rule: no bearded base for a clean-shaven player."""
    if facial is None:
        return True, 0.6, "facial hair unknown"
    code = str(base_code or "").strip().upper()
    if not code:
        return True, 0.6, "base facial-hair code unknown"
    allowed = _FACIAL_ALLOWED.get(facial)
    if allowed is None:
        return True, 0.6, f"player facial hair '{facial}' is not a known bracket"
    if code in allowed:
        return True, 1.0, None
    if facial == "clean shaven":
        return False, 0.0, f"clean-shaven player, base has facial hair '{code}'"
    return True, 0.3, f"base facial hair '{code}' is not in '{facial}'"


def _hair_outcome(kind: str | None, base_hair: Any) -> tuple[float, str | None]:
    letters = _base_hair_letters(base_hair)
    if kind is None:
        return 0.6, "hair unknown"
    if not letters:
        return 0.6, "base hair code unknown"
    if letters & HAIR_LETTERS.get(kind, set()):
        return 1.0, None
    return 0.3, f"base hair '{''.join(sorted(letters))}' is not '{kind}'"


# --- ranking (D33 Q2, option (c); D101) -------------------------------------------------------------
# Tone (the hard bucket above) and base compatibility decide; the likeness of the donor's front
# render breaks a tie inside a compatibility rank, and the identity score breaks what is left. Both
# are still measured and recorded, because D33 asks for them to be measurable later even where they
# do not order the choice. Base compatibility keeps the 2:1 hair:facial-hair ratio the recorded
# composite uses (0.10 : 0.05): the hair is what is inherited and seen from the front, the beard only
# narrows the pool.
HAIR_COMPAT_WEIGHT = 2.0
FACIAL_COMPAT_WEIGHT = 1.0


def _compat_score(candidate: Mapping[str, Any]) -> float:
    """Base compatibility in 0-1: the base's own hair and facial-hair codes, hair weighted 2:1."""
    hair = float(candidate.get("hair_score") or 0.0)
    facial = float(candidate.get("facial_score") or 0.0)
    total = HAIR_COMPAT_WEIGHT + FACIAL_COMPAT_WEIGHT
    return (HAIR_COMPAT_WEIGHT * hair + FACIAL_COMPAT_WEIGHT * facial) / total


def _rank_key(candidate: Mapping[str, Any]) -> tuple:
    """The order `choose_base` sorts by: tone, compatibility, likeness, UV identity, the name.

    **Compatibility ranks ahead of likeness.** D33 Q2(c), option (c), is JR's decision and D101
    restates it in his words — *"D33 Q2(c) stands as written: compatibility ranks ahead of
    likeness"* — so the base's own hair and facial hair come before how well the donor's front
    render matches the photo, and shape-aware likeness is a tie-breaker applied **inside** a
    compatibility rank. Do not reorder these: the likeness-first key of `199055b3` was reverted as
    `audit-c1` M-2542 F2, and a later reader "fixing" this back is repeating the same misreading.

    The first four entries are the rank (a tie on them is reported). Likeness is still computed and
    recorded on every candidate — D33 asks for it to be measured later — it just does not outrank
    compatibility. A head that was **not** measured — no front views, or a front render with no
    detectable face (M-2542 F1) — has `likeness is None` and sorts after every measured head
    **within its own compatibility rank** (`(1, 0)` against `(0, -likeness)`), so a head that could
    not be measured never wins on shape alone, and never jumps a better-compatible head either. The
    identity entry is 0 when no embedder ran, so a candidate with no measurement sorts on its name.
    """
    identity = candidate.get("identity")
    likeness = candidate.get("likeness")
    return (
        -float(candidate.get("tone_score") or 0.0),
        -float(candidate.get("compat") or 0.0),
        (0, -float(likeness)) if likeness is not None else (1, 0.0),
        -float(identity if identity is not None else 0.0),
        str(candidate.get("asset") or "").lower(),
        str(candidate.get("asset") or ""),
    )


#: The likeness term (M-2466): how much the donor's own front render already resembles the photo.
RENDER_WEIGHT = 0.8
SHAPE_WEIGHT = 0.2
#: Procrustes RMS (unit-norm landmark sets) at which the shape score reaches 0. Measured 2026-11-24,
#: 17 real photos against 17 front renders: own head 0.010-0.021 (median 0.014), others 0.010-0.024
#: (median 0.015); the 12 `buf_12` AI photos against the same heads 0.003-0.017.
SHAPE_SCALE = 0.03
#: iBUG points the shape fit uses: jaw, brows, nose, eyes and the outer lips (not the inner lips,
#: which only say whether the mouth is open).
SHAPE_POINTS = tuple(range(60))
FRONT_PNG = "front.png"
FRONT_LANDMARKS = "front.landmarks.json"
HEADSHOT_LANDMARKS_SUFFIX = ".landmarks.json"


def shape_distance(a: Any, b: Any, points: Sequence[int] = SHAPE_POINTS) -> float:
    """Procrustes RMS between two 68-point sets after removing translation, scale and rotation."""
    left = np.asarray(a, dtype=float)[list(points)]
    right = np.asarray(b, dtype=float)[list(points)]
    left = left - left.mean(axis=0)
    right = right - right.mean(axis=0)
    nl, nr = float(np.linalg.norm(left)), float(np.linalg.norm(right))
    if not nl or not nr:
        return 1.0
    left, right = left / nl, right / nr
    u, _, vt = np.linalg.svd(left.T @ right)
    rotation = u @ vt
    return float(np.sqrt(((left @ rotation - right) ** 2).sum(axis=1).mean()))


def _landmark_points(path: Path) -> np.ndarray | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        points = np.asarray(payload.get("points"), dtype=float)
    except (OSError, ValueError, AttributeError):
        return None
    return points if points.shape == (68, 2) else None


def render_likeness(
    head_dir: Path,
    headshot_vector: np.ndarray | None,
    photo_points: np.ndarray | None,
    embed: Callable[[Path], Any] | None,
) -> dict | None:
    """One head's `{render_cosine, shape_rms, shape_score, likeness, likeness_measure,
    likeness_reason}`, or None when it has no front views.

    **A failed measurement is not a number (M-2542 F1).** When the embedder finds no face in the
    render, the render term is missing because the head cannot be measured, so `likeness` is None
    with `likeness_reason: "no_face_detected"` — the shape score is a different scale and is never
    substituted for it. Whether a number is present, `likeness_measure` says what it is made of:

    - `render+shape` — the full blend, both terms present (`likeness_reason: None`);
    - `render_only` — the render term alone, when the shape landmarks are missing (`no_shape`);
    - `shape_only` — a run with no embedder, a capability gap that hits every head equally; kept,
      but labelled as a different measure (`no_embedder`), never reported as a render likeness.

    None with no front views is `no_front_views` when `choose_base` records it.
    """
    front = head_dir / FRONT_PNG
    landmarks = head_dir / FRONT_LANDMARKS
    if not front.is_file():
        return None
    out: dict[str, Any] = {
        "render_cosine": None,
        "shape_rms": None,
        "shape_score": None,
        "likeness": None,
        "likeness_measure": None,
        "likeness_reason": None,
    }
    render_expected = embed is not None and headshot_vector is not None
    if render_expected:
        vec = np.asarray(embed(front), dtype=float).ravel()
        if vec.size and np.any(vec):
            out["render_cosine"] = round(cosine(headshot_vector, vec), 6)
    if photo_points is not None and landmarks.is_file():
        head_points = _landmark_points(landmarks)
        if head_points is not None:
            rms = shape_distance(photo_points, head_points)
            out["shape_rms"] = round(rms, 6)
            out["shape_score"] = round(1.0 - min(1.0, rms / SHAPE_SCALE), 6)

    if render_expected and out["render_cosine"] is None:
        # The render has no detectable face: an unmeasurable head. JR's ruling (M-2542 F1) is
        # "score it as unknown" — shape alone (0.43-0.9) must never stand in for a measured blend
        # (up to about 0.4), or an unmeasured head outranks one measured well.
        out["likeness_reason"] = "no_face_detected"
        return out
    if not render_expected:
        # No embedder for the whole run: a capability gap that hits every head equally. Shape is
        # kept, but as its own labelled measure — never blended in as if it were a render likeness.
        if out["shape_score"] is not None:
            out["likeness"] = out["shape_score"]
            out["likeness_measure"] = "shape_only"
        out["likeness_reason"] = "no_embedder"
        return out
    if out["shape_score"] is None:
        # Render measured, shape not available: the blend is the render cosine alone (renormalised).
        out["likeness"] = out["render_cosine"]
        out["likeness_measure"] = "render_only"
        out["likeness_reason"] = "no_shape"
        return out
    out["likeness"] = round(
        RENDER_WEIGHT * out["render_cosine"] + SHAPE_WEIGHT * out["shape_score"], 6
    )
    out["likeness_measure"] = "render+shape"
    return out


def cosine(a: Any, b: Any) -> float:
    """Cosine similarity of two embeddings; a zero vector scores 0 instead of dividing by zero."""
    left = np.asarray(a, dtype=float).ravel()
    right = np.asarray(b, dtype=float).ravel()
    if left.size != right.size or left.size == 0:
        return 0.0
    norm = float(np.linalg.norm(left) * np.linalg.norm(right))
    return float(np.dot(left, right) / norm) if norm else 0.0


_RECOGNIZER: Callable[[np.ndarray], Any] | None = None


def _insightface_recognizer() -> Callable[[np.ndarray], Any]:
    """One lazy InsightFace `buffalo_l` recognizer (`detection` + `recognition`), on CPU."""
    global _RECOGNIZER
    if _RECOGNIZER is None:
        from . import landmarks  # noqa: PLC0415 - heavy optional stack loaded lazily

        _RECOGNIZER = landmarks.load_face_analysis(["detection", "recognition"])
    return _RECOGNIZER


def extract_embedding(
    path: Path | str,
    *,
    recognizer: Callable[[np.ndarray], Any] | None = None,
) -> np.ndarray | None:
    """ArcFace embedding for the largest detected face in `path`, or None when no face is found."""
    from . import landmarks  # noqa: PLC0415 - reuses _read_bgr and largest_face

    image = landmarks._read_bgr(Path(path))
    faces = (recognizer or _insightface_recognizer())(image)
    best = landmarks.largest_face(faces)
    if best is None:
        return None
    vec = getattr(best, "normed_embedding", None)
    if vec is None:
        vec = getattr(best, "embedding", None)
    if vec is None:
        return None
    arr = np.asarray(vec, dtype=float).ravel()
    return arr if arr.size > 0 else None


def insightface_embedder(
    *,
    recognizer: Callable[[np.ndarray], Any] | None = None,
) -> Callable[[Path], np.ndarray]:
    """Return an `embed(path) -> np.ndarray` callable backed by InsightFace `buffalo_l`."""
    rec = recognizer or _insightface_recognizer()

    def embed(path: Path) -> np.ndarray:
        vec = extract_embedding(path, recognizer=rec)
        return vec if vec is not None else np.array([], dtype=float)

    return embed


def arcface_cosine(
    image_a: Path | str,
    image_b: Path | str,
    *,
    recognizer: Callable[[np.ndarray], Any] | None = None,
) -> float | None:
    """ArcFace cosine similarity between the largest face in `image_a` and `image_b`, or None."""
    vec_a = extract_embedding(image_a, recognizer=recognizer)
    if vec_a is None:
        return None
    vec_b = extract_embedding(image_b, recognizer=recognizer)
    if vec_b is None:
        return None
    return cosine(vec_a, vec_b)


# --- texture tone & crops --------------------------------------------------------------------------

_LSTAR_TONE_THRESHOLDS: tuple[tuple[float, int], ...] = (
    (60.0, 1),
    (55.5, 2),
    (48.0, 3),
    (40.0, 4),
    (33.0, 5),
    (27.0, 6),
)


def infer_texture_tone(texture: Path | str) -> int | None:
    """Measure Frostbite skin tone 1..7 from a UV `_color` texture's pure forehead patch.

    **Measurement only (D33 Q1, option (a)):** the matcher never calls this. JR's ruling is
    that a head's tone comes from the roster or from the game's own name code and that no tone is
    invented, because this guess disagrees with the roster for 8 of 25 real heads (M-1621 F1). It
    stays as the offline yardstick for measuring that disagreement.

    Returns `None` when the file is missing, smaller than 64x64, or unreadable by Pillow.
    """
    path = Path(texture)
    if not path.is_file():
        return None

    from PIL import Image  # noqa: PLC0415 - keeps module importable without Pillow

    try:
        with Image.open(path) as image:
            if image.width < 64 or image.height < 64:
                return None
            rgb = np.asarray(image.convert("RGB"), dtype=float) / 255.0
    except Exception:
        return None

    height, width = rgb.shape[:2]
    r0, r1 = int(round(0.21 * height)), int(round(0.26 * height))
    c0, c1 = int(round(0.44 * width)), int(round(0.56 * width))
    patch = rgb[r0:r1, c0:c1]
    if patch.size == 0:
        return None

    linear = np.where(patch <= 0.04045, patch / 12.92, ((patch + 0.055) / 1.055) ** 2.4)
    luminance = 0.2126 * linear[..., 0] + 0.7152 * linear[..., 1] + 0.0722 * linear[..., 2]
    y_med = max(0.0, float(np.median(luminance)))
    l_star = 116.0 * float(np.cbrt(y_med)) - 16.0
    for threshold, tone in _LSTAR_TONE_THRESHOLDS:
        if l_star >= threshold:
            return tone
    return 7


def _crop_box(points: Any, width: int, height: int, margin: float = 0.25,
              scale: tuple[float, float] | None = None) -> tuple[int, int, int, int] | None:
    pts = np.asarray(points, dtype=float)
    if pts.ndim != 2 or pts.shape[1] != 2 or pts.shape[0] < 3:
        return None
    if scale and scale[0] and scale[1]:
        pts = pts * np.array(scale, dtype=float)
    x0, y0 = pts.min(axis=0)
    x1, y1 = pts.max(axis=0)
    side = max(x1 - x0, y1 - y0) * (1.0 + 2.0 * margin)
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    left = max(0, int(round(cx - side / 2)))
    top = max(0, int(round(cy - side / 2)))
    right = min(width, int(round(cx + side / 2)))
    bottom = min(height, int(round(cy + side / 2)))
    if right - left < 2 or bottom - top < 2:
        return None
    return left, top, right, bottom


def _normalize_landmark_size(payload: Mapping[str, Any]) -> tuple[int, int] | None:
    raw = payload.get("image_size") or payload.get("size")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
        return (int(raw), int(raw))
    if isinstance(raw, (list, tuple)) and len(raw) == 2 and raw[0] and raw[1]:
        return (int(raw[0]), int(raw[1]))
    return None


def frontal_crop(texture: Path, out_png: Path, size: int = 224) -> tuple[str, tuple[int, int] | None]:
    """A frontal crop of one `_color` texture, saved at `size`². Returns (how, landmarks size).

    With a sibling `landmarks.json` the crop is the face's landmark bounding box; without one the
    whole UV sheet is resized, and the caller says so in its reasons. Pillow is imported here so the
    module stays importable on a machine with no imaging stack."""
    from PIL import Image  # noqa: PLC0415 - only the identity step needs it

    landmarks = texture.with_name("landmarks.json")
    box = None
    size_tuple: tuple[int, int] | None = None
    if landmarks.is_file():
        try:
            payload = json.loads(landmarks.read_text(encoding="utf-8"))
            if isinstance(payload, Mapping):
                points = payload.get("points")
                size_tuple = _normalize_landmark_size(payload)
            else:
                points = None
        except (OSError, json.JSONDecodeError):
            points = None
    else:
        points = None

    with Image.open(texture) as image:
        rgb = image.convert("RGB")
        if points:
            scale = None
            if size_tuple and size_tuple[0] and size_tuple[1]:
                scale = (rgb.width / float(size_tuple[0]), rgb.height / float(size_tuple[1]))
            box = _crop_box(points, rgb.width, rgb.height, scale=scale)
        if box:
            rgb = rgb.crop(box).resize((size, size), Image.LANCZOS)
            canvas = Image.new("RGB", (size * 2, size * 2), (0, 0, 0))
            canvas.paste(rgb, (size // 2, size // 2))
            rgb = canvas
        else:
            rgb = rgb.resize((size, size), Image.LANCZOS)
        out_png.parent.mkdir(parents=True, exist_ok=True)
        rgb.save(out_png, format="PNG")
    return ("landmarks" if box else "whole-sheet", size_tuple)


# --- the choice ------------------------------------------------------------------------------------

def _rows(index: dict | list) -> list[dict]:
    if isinstance(index, list):
        return [row for row in index if isinstance(row, dict)]
    if not isinstance(index, dict):
        raise FacescanMatchError(f"library index must be a dict or a list, got {type(index).__name__}")
    rows = index.get("heads")
    if rows is None:
        rows = index.get("library") or index.get("rows") or []
    return [row for row in rows if isinstance(row, dict)]


def choose_base(
    player: dict,
    headshot: Path | str,
    index: dict | list,
    embed: Callable[[Path], Any] | None = None,
    *,
    crop_size: int = 224,
) -> dict:
    """Pick one base head for `player` from `index`, returning `{"asset", "score", "likeness",
    "likeness_measure", "likeness_reason", "render_cosine", "reasons"}`.

    `player` may carry `tone` (a headshot bracket such as `"light"` or a head digit), `head_tone`, or
    `skin_tone`/`skinTone` 1-8, plus `hair` and `facial_hair`. The choice is ranked on tone, then
    base compatibility, then likeness (the tie-breaker **inside** the compatibility rank), then the
    identity cosine (a tie-breaker), then the asset name — D33 Q2(c), restated by D101: compatibility
    ranks ahead of likeness. `score` is the composite that carries the identity term and is recorded,
    not ranked. `embed(path) -> np.ndarray` is an injected ArcFace-family embedder; without one the
    identity entry is 0 for every candidate and the reasons say so. A row with `tone: null` (a head
    no roster player owns) is never picked for a player who has a tone, and the tone is never
    inferred (D33 Q1, option (a)). **`likeness` is `None` when the head was not measured**, with
    `likeness_reason` naming why (`no_face_detected` for a render with no detectable face,
    `no_front_views`, or `no_embedder` for a run with no embedder and no shape); such a head ranks
    after every measured head **inside its compatibility rank** (M-2542 F1). `likeness_measure` says
    what a measured number is made of (`render+shape`, `render_only`, `shape_only`). Raises
    `FacescanMatchError` for a missing headshot, an empty library, or no candidate inside the
    player's tone bucket.
    """
    if not isinstance(player, dict):
        raise TypeError(f"player must be a dict, got {type(player).__name__}")
    if embed is not None and not callable(embed):
        raise TypeError("embed must be callable: embed(path) -> np.ndarray")

    headshot_path = Path(headshot)
    if not headshot_path.is_file():
        raise FacescanMatchError(f"headshot not found: {headshot_path}")

    rows = _rows(index)
    if not rows:
        raise FacescanMatchError("base-head library is empty: run build_library first")

    digits, tone_line = player_tone(player)
    facial = player_facial(player)
    kind = hair_kind(_first(player, ("hair", "hair_style", "hairStyle")))
    reasons: list[str] = [tone_line]
    rejections: list[str] = []

    # 1. Skin tone: hard filter, never across a bucket. A head with no tone is never picked for a
    # player who has one (D33 Q1a): the tone is not guessed from the texture or the name.
    candidates: list[dict] = []
    for row in rows:
        asset = str(row.get("asset") or "")
        if not asset:
            continue
        tone = row.get("tone")
        try:
            tone = int(tone) if tone not in (None, "") else None
        except (TypeError, ValueError):
            tone = None
        if digits is None:
            tone_score = 0.5
        elif tone is None:
            rejections.append(
                f"rejected {asset}: tone unknown (no roster head owns it, tone not inferred), "
                f"cannot sit in bucket {digits}"
            )
            continue
        elif tone not in digits:
            rejections.append(f"rejected {asset}: tone digit {tone} outside bucket {digits}")
            continue
        else:
            anchor = sum(digits) / len(digits)
            tone_score = 1.0 - min(1.0, abs(tone - anchor) / (HEAD_TONE_MAX - 1))
        candidates.append({
            "row": row,
            "asset": asset,
            "tone": tone,
            "tone_score": tone_score,
        })

    if not candidates:
        raise FacescanMatchError(
            f"no base head in tone bucket {digits} (library has {len(rows)} heads)", rejections
        )

    # 2a. Facial hair can veto before any embedding work is done.
    kept: list[dict] = []
    for candidate in candidates:
        keep, facial_score, why = _facial_outcome(facial, candidate["row"].get("facial_hair"))
        if not keep:
            rejections.append(f"rejected {candidate['asset']}: {why}")
            continue
        candidate["facial_score"] = facial_score
        if why:
            candidate["facial_note"] = why
        kept.append(candidate)
    if not kept:
        raise FacescanMatchError(
            f"every base in tone bucket {digits} was rejected for {facial or 'facial hair'}",
            rejections,
        )

    headshot_vector = None
    if embed is not None:
        headshot_vector = np.asarray(embed(headshot_path), dtype=float).ravel()
        if headshot_vector.size == 0:
            raise FacescanMatchError(f"embedder returned an empty vector for {headshot_path}")
    photo_points = _landmark_points(headshot_path.with_name(headshot_path.stem + HEADSHOT_LANDMARKS_SUFFIX))

    # 2b. Hair compatibility, then likeness, then identity (tie-breakers since D33 Q2c).
    with tempfile.TemporaryDirectory(prefix="facescan-match-") as tmp:
        tmp_dir = Path(tmp)
        for candidate in kept:
            row = candidate["row"]
            texture = base_heads.color_path(index, row)
            candidate["texture"] = texture
            candidate["hair_score"], hair_note = _hair_outcome(kind, row.get("hair"))
            if hair_note:
                candidate["hair_note"] = hair_note
            likeness = render_likeness(texture.parent, headshot_vector, photo_points, embed)
            if likeness is not None:
                candidate.update(likeness)
            else:
                # No front views at all: unknown, and the reason is recorded rather than left null.
                candidate["likeness"] = None
                candidate["likeness_measure"] = None
                candidate["likeness_reason"] = "no_front_views"

            if embed is None:
                candidate["identity"] = None
                continue
            if not texture.is_file():
                candidate["identity"] = 0.5
                candidate["identity_note"] = f"texture missing ({texture}), identity neutral"
                continue
            crop = tmp_dir / f"{candidate['asset']}.png"
            try:
                how, _ = frontal_crop(texture, crop, size=crop_size)
            except Exception as exc:  # a corrupt texture must not take the whole choice down
                candidate["identity"] = 0.5
                candidate["identity_note"] = f"texture unreadable ({exc})"
                continue
            cand_vec = np.asarray(embed(crop), dtype=float).ravel()
            if not np.any(cand_vec) and texture.is_file():
                cand_vec = np.asarray(embed(texture), dtype=float).ravel()
                how = "full-texture"
            similarity = cosine(headshot_vector, cand_vec)
            candidate["identity"] = (similarity + 1.0) / 2.0
            candidate["identity_cosine"] = similarity
            candidate["crop"] = how

    # 3. Score (recorded) and rank (tone, compatibility, likeness, identity, name) — D33 Q2(c),
    # restated by D101: compatibility ranks ahead of likeness. The composite still carries the
    # identity term for measurement, but it no longer orders anything: ArcFace on a UV texture is
    # noise (M-1648 F2), so it must not outvote the base's own hair.
    for candidate in kept:
        identity = candidate.get("identity")
        candidate["compat"] = round(_compat_score(candidate), 6)
        if identity is None:
            score = (0.75 * candidate["tone_score"]
                     + 0.15 * candidate["hair_score"]
                     + 0.10 * candidate["facial_score"])
        else:
            score = (0.50 * candidate["tone_score"]
                     + 0.35 * identity
                     + 0.10 * candidate["hair_score"]
                     + 0.05 * candidate["facial_score"])
        candidate["score"] = round(float(score), 6)

    order = sorted(kept, key=_rank_key)
    choice = order[0]
    top = [c for c in order if _rank_key(c)[:4] == _rank_key(choice)[:4]]

    reasons.extend(sorted(rejections))
    tone_label = f"tone digit {choice['tone']}" if choice["tone"] is not None else "tone unknown"
    reasons.append(
        f"choice: {choice['asset']} (score {choice['score']:.4f}, {tone_label})"
    )
    measured = [c for c in kept if c.get("likeness") is not None]
    unjudged = [c for c in kept if c.get("likeness") is None]
    measure = choice.get("likeness_measure")
    if choice.get("likeness") is not None:
        render_text = ("n/a" if choice.get("render_cosine") is None
                       else f"{choice['render_cosine']:+.4f}")
        shape_text = ("n/a" if choice.get("shape_score") is None
                      else f"{choice['shape_score']:.3f} (rms {choice['shape_rms']:.4f})")
        if measure == "shape_only":
            reasons.append(
                f"likeness: {choice['likeness']:.4f} = shape only (no embedder: a different measure, "
                f"never a render likeness); {len(measured)} of {len(kept)} candidates measured this way"
            )
        elif measure == "render_only":
            reasons.append(
                f"likeness: {choice['likeness']:.4f} = front-render cosine {render_text} alone "
                f"(no shape landmarks); {len(measured)} of {len(kept)} candidates measured"
            )
        else:
            reasons.append(
                f"likeness: {choice['likeness']:.4f} = front-render cosine {render_text}, "
                f"shape {shape_text} ({len(measured)} of {len(kept)} candidates have a measured likeness)"
            )
    else:
        reasons.append(
            f"likeness: unknown for {choice['asset']} "
            f"({choice.get('likeness_reason') or 'no_measurement'}): an unmeasured head ranks after "
            f"every measured one inside its compatibility rank "
            f"({len(measured)} of {len(kept)} candidates measured)"
        )
    if unjudged:
        named = ", ".join(
            f"{c['asset']} ({c.get('likeness_reason') or 'no_measurement'})" for c in unjudged[:6]
        )
        more = f" and {len(unjudged) - 6} more" if len(unjudged) > 6 else ""
        reasons.append(
            f"likeness: {len(unjudged)} of {len(kept)} candidates never judged: {named}{more}"
        )
    reasons.append(
        f"rank: {tone_label}, base compatibility {choice['compat']:.2f} "
        f"(hair {choice['hair_score']:.2f}, facial {choice['facial_score']:.2f}), then likeness "
        "(compatibility ahead of likeness: D33 Q2(c), D101)"
    )
    if choice.get("identity_cosine") is not None:
        crop_kind = choice.get("crop", "frontal")
        note = " (full-sheet fallback: no face in landmark crop)" if crop_kind == "full-texture" else ""
        reasons.append(
            f"identity: cosine {choice['identity_cosine']:+.4f} on the {crop_kind} crop{note} "
            "(tie-break only, not ranked)"
        )
    else:
        reasons.append(
            "identity: no embedder, choice is tone + compatibility only"
            if choice.get("likeness") is None
            else "identity: no embedder, not measured; the order is tone and compatibility, then "
                 "the labelled shape-only measure"
        )
    # Every candidate's caveat is named, chosen or not, so a bad pool is visible in the CSV.
    for candidate in sorted(kept, key=lambda c: c["asset"].lower()):
        for key, label in (("hair_note", "hair"), ("facial_note", "facial"), ("identity_note", "identity")):
            if candidate.get(key):
                reasons.append(f"{label}: {candidate['asset']}: {candidate[key]}")
    if len(top) > 1:
        reasons.append(
            f"tie-break: {len(top)} candidates at the same tone, compatibility and likeness, "
            f"identity then asset name ascending -> {choice['asset']}"
        )

    return {
        "asset": choice["asset"],
        "score": choice["score"],
        "likeness": choice.get("likeness"),
        "likeness_measure": choice.get("likeness_measure"),
        "likeness_reason": choice.get("likeness_reason"),
        "render_cosine": choice.get("render_cosine"),
        "reasons": reasons,
    }
