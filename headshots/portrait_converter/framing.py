"""Framing profiles for the Project Mu portrait converter (PORTRAIT_PIPELINE_PLAN §2.6, U5).

The one-portrait spike (`docs/reference/P8_15_ONE_PORTRAIT_SPIKE.md` §4 item 5) observed that the
converter's legacy defaults (headroom 5%, side margin 3%, contain-fit) scale a wide 700x508 cutout
by width (`y=145..512` on the 512x512 canvas), while a vanilla `plpo_CokerJalen` portrait spans
`y=88..512` (~17% headroom) with a larger head inside the medallion.

    *** PROVISIONAL / NOT MEASURED ***

    `madden_portrait` currently carries PROVISIONAL constants derived from that single spike
    observation (17% headroom, height-basis scale so a wide cutout runs off the sides). The
    Wave-0 PC step -- export 3-5 vanilla portraits and measure the median opaque bbox (plan §2.6,
    Q5/R6) -- has NOT run yet. Update `_PROVISIONAL_MADDEN_*` below from that measurement and flip
    `measured` to True when it does.

Profiles are mappings with four framing parameters:

- `headroom_ratio`: top margin as a fraction of canvas height;
- `bottom_padding_ratio`: bottom chin/chest padding as a fraction of canvas height;
- `side_margin_ratio`: side margin as a fraction of canvas width (used by `contain`/`width` fit);
- `scale_basis`: `"contain"` (legacy: scale = min(width, height) fit), `"height"` (scale the
  subject to fill the height below the headroom, centering a wide subject horizontally and letting
  it run off the sides), or `"width"` (scale to the side margins).

`DEFAULT_FRAME_PROFILE` is `legacy` until the Wave-0 measurement lands; `madden_portrait` is
selected explicitly and is refused while its `measured` flag is False (a profile mapping that
explicitly sets `measured: True` is the only opt-in), so the provisional constants are never
applied or silently swapped for another profile.

`resolve_framing_profile(...)` turns `None` (legacy), a profile name/alias, or a mapping into the
normalized parameters. `contact_sheet(...)` renders the legacy and `madden_portrait` panels side
by side (plus a vanilla placeholder until Wave-0 exports exist) for JR's review; its CLI is
`python3 -m headshots.portrait_converter.framing contact-sheet --out FILE --source IMG ...`.
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

from PIL import Image, ImageDraw, ImageOps

#: The converter's historical defaults (`frame_headshot` signature defaults, unchanged).
LEGACY_DEFAULTS: dict[str, Any] = {
    "headroom_ratio": 0.05,
    "bottom_padding_ratio": 0.0,
    "side_margin_ratio": 0.03,
    "scale_basis": "contain",
}

# ---------------------------------------------------------------------------------------------------
# PROVISIONAL `madden_portrait` constants -- NOT MEASURED.
# Derived only from the spike's single vanilla observation (plpo_CokerJalen spans y=88..512 on
# 512x512 => ~17% headroom, larger head scale). Replace from the Wave-0 PC measurement: export 3-5
# vanilla portraits (MmcHarness.exe export-texture), measure the median opaque bbox on 512x512, set
# the constants here and flip `measured` to True (PORTRAIT_PIPELINE_PLAN §2.6 / §8 Q5, R6).
# ---------------------------------------------------------------------------------------------------
_PROVISIONAL_MADDEN_HEADROOM_RATIO = 0.17
_PROVISIONAL_MADDEN_BOTTOM_PADDING_RATIO = 0.0
_PROVISIONAL_MADDEN_SIDE_MARGIN_RATIO = 0.0
_PROVISIONAL_MADDEN_SCALE_BASIS = "height"

#: The profile the production portrait install uses by default: `legacy` until Wave-0 measures the
#: `madden_portrait` constants and flips `measured` to True (audit-cp F3). Turning `madden_portrait` on
#: is then an explicit `--frame-profile madden_portrait` / `frame_profile="madden_portrait"` step.
DEFAULT_FRAME_PROFILE = "legacy"


def _require_measured(profile: Mapping[str, Any], where: str) -> None:
    """Refuse a profile explicitly marked unmeasured (PROVISIONAL; audit-cp F3/M-5218)."""
    if profile.get("measured") is False:
        raise ValueError(
            f"framing profile {where} is PROVISIONAL (measured is False); measure the Wave-0 "
            "vanilla export and set measured=True in framing.py before using it")

#: Named framing profiles. `legacy` is the converter's pre-U5 5% / 3% contain-fit framing.
FRAMING_PROFILES: dict[str, dict[str, Any]] = {
    "legacy": {
        "name": "legacy",
        **LEGACY_DEFAULTS,
        "provisional": False,
        "measured": True,
        "source": "legacy converter defaults (headroom 0.05, bottom 0.0, side 0.03, contain fit)",
    },
    "madden_portrait": {
        "name": "madden_portrait",
        "headroom_ratio": _PROVISIONAL_MADDEN_HEADROOM_RATIO,
        "bottom_padding_ratio": _PROVISIONAL_MADDEN_BOTTOM_PADDING_RATIO,
        "side_margin_ratio": _PROVISIONAL_MADDEN_SIDE_MARGIN_RATIO,
        "scale_basis": _PROVISIONAL_MADDEN_SCALE_BASIS,
        "provisional": True,
        "measured": False,
        "source": (
            "PROVISIONAL, NOT MEASURED: P8_15_ONE_PORTRAIT_SPIKE.md §4 item 5 (vanilla "
            "plpo_CokerJalen spans y=88..512 on 512x512, ~17% headroom, larger head); awaiting "
            "the Wave-0 vanilla export measurement (PORTRAIT_PIPELINE_PLAN §2.6, §8 Q5/R6)"
        ),
    },
}

#: Names/aliases that resolve to the legacy framing (5% headroom, 3% side margin, contain fit).
LEGACY_PROFILE_ALIASES = frozenset({"legacy", "default", "none", "null", "classic", ""})

_PROFILE_PARAM_KEYS = ("headroom_ratio", "bottom_padding_ratio", "side_margin_ratio", "scale_basis")
_PROFILE_METADATA_KEYS = frozenset({"name", "provisional", "measured", "source", "note", "description"})
_SCALE_BASES = ("contain", "height", "width")


def framing_profile(name: str) -> dict[str, Any]:
    """Return a copy of the named framing profile (or its legacy alias); unknown name -> ValueError."""
    if not isinstance(name, str):
        raise ValueError(f"framing profile name must be a string, got {type(name).__name__}")
    key = name.strip().lower()
    if key in LEGACY_PROFILE_ALIASES:
        key = "legacy"
    if key not in FRAMING_PROFILES:
        known = ", ".join(sorted(FRAMING_PROFILES))
        raise ValueError(f"unknown framing profile {name!r}; known profiles: {known}")
    return dict(FRAMING_PROFILES[key])


def _normalize_params(raw: Mapping[str, Any], *, base: Mapping[str, Any], where: str) -> dict[str, Any]:
    """Validate framing parameter keys/types, filling unspecified keys from `base`."""
    params: dict[str, Any] = {key: base[key] for key in _PROFILE_PARAM_KEYS}
    for key, value in raw.items():
        if key in _PROFILE_METADATA_KEYS:
            continue
        if key not in _PROFILE_PARAM_KEYS:
            raise ValueError(f"framing profile {where}: unknown key {key!r}")
        params[key] = value
    for key in ("headroom_ratio", "bottom_padding_ratio", "side_margin_ratio"):
        value = params[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"framing profile {where}: {key} must be a number, got {value!r}")
        params[key] = float(value)
    basis = params["scale_basis"]
    if not isinstance(basis, str) or basis.strip().lower() not in _SCALE_BASES:
        raise ValueError(
            f"framing profile {where}: scale_basis must be one of {', '.join(_SCALE_BASES)}, "
            f"got {basis!r}"
        )
    params["scale_basis"] = basis.strip().lower()
    return params


def resolve_framing_profile(frame_profile: Any = None) -> dict[str, Any]:
    """Resolve `None` (legacy), a profile name/alias, or a profile mapping to framing parameters.

    A profile whose `measured` flag is False (`madden_portrait` before the Wave-0 measurement) is
    refused with `ValueError`; a mapping naming it may assert `measured: True` explicitly, but a
    mapping that merely names it is refused too. Also raises `ValueError` for an unknown profile
    name, an unknown mapping key, or a bad parameter.
    """
    if frame_profile is None:
        return _normalize_params({}, base=LEGACY_DEFAULTS, where="legacy")
    if isinstance(frame_profile, str):
        profile = framing_profile(frame_profile)
        _require_measured(profile, repr(frame_profile))
        return _normalize_params(profile, base=LEGACY_DEFAULTS, where=repr(frame_profile))
    if isinstance(frame_profile, Mapping):
        base = LEGACY_DEFAULTS
        name = frame_profile.get("name")
        named: Mapping[str, Any] | None = None
        if isinstance(name, str):
            named = framing_profile(name)
            base = named
        if named is not None and named.get("measured") is False:
            if frame_profile.get("measured") is not True:
                _require_measured(named, repr(name))
        elif frame_profile.get("measured") is False:
            raise ValueError(
                "framing profile mapping declares measured=False; refusing to use provisional framing")
        return _normalize_params(frame_profile, base=base, where="mapping")
    raise ValueError(
        "frame_profile must be None, a profile name, or a mapping, got "
        f"{type(frame_profile).__name__}"
    )


def effective_framing(
    frame_profile: Any = None,
    *,
    headroom_ratio: float | None = None,
    bottom_padding_ratio: float | None = None,
    side_margin_ratio: float | None = None,
) -> dict[str, Any]:
    """The profile parameters with explicit keyword ratios taking precedence.

    An explicit numeric ratio always overrides the profile, including a value equal to the legacy
    default (so `effective_framing("madden_portrait", headroom_ratio=0.05)` returns 0.05). The
    converter's `headroom_ratio`/`bottom_padding_ratio`/`side_margin_ratio` keywords default to
    `None`, so only a value the caller actually passed overrides the profile.
    """
    params = resolve_framing_profile(frame_profile)
    for key, value in (
        ("headroom_ratio", headroom_ratio),
        ("bottom_padding_ratio", bottom_padding_ratio),
        ("side_margin_ratio", side_margin_ratio),
    ):
        if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        params[key] = float(value)
    return params


# --- contact sheet --------------------------------------------------------------------------------
def _load_rgba(source: Any) -> Image.Image:
    """Load a source cutout (path, bytes or PIL Image) as RGBA."""
    if isinstance(source, Image.Image):
        return source.convert("RGBA")
    if isinstance(source, (str, Path)):
        with Image.open(source) as opened:
            return opened.convert("RGBA")
    if isinstance(source, (bytes, bytearray)):
        with Image.open(io.BytesIO(source)) as opened:
            return opened.convert("RGBA")
    raise ValueError(f"contact sheet source must be a path, bytes or PIL Image, got {type(source).__name__}")


def _checker(panel_size: int, square: int = 8) -> Image.Image:
    """A neutral checkerboard so transparent portrait pixels are visible."""
    bg = Image.new("RGBA", (panel_size, panel_size), (205, 205, 205, 255))
    draw = ImageDraw.Draw(bg)
    for y in range(0, panel_size, square):
        for x in range(0, panel_size, square):
            if ((x // square) + (y // square)) % 2:
                draw.rectangle((x, y, x + square - 1, y + square - 1), fill=(160, 160, 160, 255))
    return bg


def _profile_caption(frame_profile: Any) -> tuple[str, str]:
    """Two short caption lines (name, parameters) for a profile or mapping."""
    params = resolve_framing_profile(frame_profile)
    if isinstance(frame_profile, str):
        profile = framing_profile(frame_profile)
        name = str(profile.get("name", frame_profile))
        provisional = bool(profile.get("provisional"))
    else:
        name = "custom"
        provisional = False
    label = f"{name} (PROVISIONAL)" if provisional else name
    head = int(round(params["headroom_ratio"] * 100))
    side = int(round(params["side_margin_ratio"] * 100))
    detail = f"{head}% headroom, {side}% side, {params['scale_basis']} fit"
    return label, detail


def contact_sheet(
    sources: Any,
    out_path: str | Path,
    *,
    panel_size: int = 256,
    profiles: Sequence[Any] = ("legacy", "madden_portrait"),
    vanilla: Any = None,
    include_vanilla_placeholder: bool = True,
    source_labels: Sequence[str] | None = None,
    title: str | None = "Portrait framing: legacy vs madden_portrait (PROVISIONAL constants)",
) -> Path:
    """Render side-by-side framing panels (legacy vs profile) for JR's visual review.

    One row per source cutout; one column per profile in `profiles`, plus a vanilla reference
    column: `vanilla` may be a path/bytes/PIL Image (or a per-row sequence), or `None` to draw a
    clearly labelled placeholder saying the Wave-0 PC export measure is still pending.
    Writes a PNG to `out_path` and returns its `Path`.
    """
    from headshots.portrait_converter.converter import frame_headshot

    if isinstance(sources, (str, Path, Image.Image, bytes, bytearray)):
        source_list = [sources]
    else:
        source_list = list(sources)
    if not source_list:
        raise ValueError("contact_sheet needs at least one source image")
    if not isinstance(panel_size, int) or panel_size < 16:
        raise ValueError(f"panel_size must be an integer >= 16, got {panel_size!r}")
    profile_list = list(profiles)
    if not profile_list:
        raise ValueError("contact_sheet needs at least one framing profile")

    if vanilla is None:
        vanilla_list = [None] * len(source_list)
    elif isinstance(vanilla, (list, tuple)):
        vanilla_list = list(vanilla)
        if not vanilla_list:
            vanilla_list = [None] * len(source_list)
    else:
        vanilla_list = [vanilla]

    show_vanilla = vanilla is not None or include_vanilla_placeholder
    ncols = len(profile_list) + (1 if show_vanilla else 0)
    profile_caps = [_profile_caption(p) for p in profile_list]
    if source_labels is None:
        labels = [
            Path(s).name if isinstance(s, (str, Path)) else f"source {i + 1}"
            for i, s in enumerate(source_list)
        ]
    else:
        labels = [str(label) for label in source_labels]
        if len(labels) < len(source_list):
            labels += [f"source {i + 1}" for i in range(len(labels), len(source_list))]

    margin = 10
    row_label_h = 14
    caption_h = 28
    footer_h = 34
    title_h = 24 if title else 0
    width = margin + ncols * panel_size + (ncols - 1) * margin + margin
    row_h = row_label_h + panel_size + caption_h + margin
    height = margin + title_h + len(source_list) * row_h + footer_h

    sheet = Image.new("RGBA", (width, height), (245, 245, 245, 255))
    draw = ImageDraw.Draw(sheet)
    if title:
        draw.text((margin, margin), str(title), fill=(20, 20, 20, 255))

    placeholder_text = "vanilla export\nPENDING Wave-0 PC\n(3-5 portraits)"

    for row_index, source in enumerate(source_list):
        src = _load_rgba(source)
        y0 = margin + title_h + row_index * row_h
        draw.text(
            (margin, y0),
            f"{labels[row_index]} ({src.width}x{src.height})",
            fill=(60, 60, 60, 255),
        )
        panel_y = y0 + row_label_h
        for col_index, profile in enumerate(profile_list):
            x0 = margin + col_index * (panel_size + margin)
            framed = frame_headshot(
                src, width=panel_size, height=panel_size, frame_profile=profile
            )
            panel = _checker(panel_size)
            panel.alpha_composite(framed)
            sheet.paste(panel, (x0, panel_y))
            label, detail = profile_caps[col_index]
            draw.text((x0, panel_y + panel_size + 2), label, fill=(20, 20, 20, 255))
            draw.text((x0, panel_y + panel_size + 14), detail, fill=(80, 80, 80, 255))

        if show_vanilla:
            col_index = len(profile_list)
            x0 = margin + col_index * (panel_size + margin)
            vanilla_src = vanilla_list[row_index % len(vanilla_list)]
            panel = _checker(panel_size)
            if vanilla_src is None:
                overlay = Image.new("RGBA", (panel_size, panel_size), (255, 255, 255, 180))
                panel.alpha_composite(overlay)
                pdraw = ImageDraw.Draw(panel)
                pdraw.multiline_text(
                    (max(2, panel_size // 12), max(2, panel_size // 3)),
                    placeholder_text,
                    fill=(90, 30, 30, 255),
                    spacing=2,
                )
                vanilla_label = "vanilla export (placeholder)"
                vanilla_detail = "pending Wave-0 measurement"
            else:
                ref = _load_rgba(vanilla_src)
                fitted = ImageOps.fit(ref, (panel_size, panel_size), method=Image.Resampling.LANCZOS)
                panel.alpha_composite(fitted)
                vanilla_label = "vanilla export"
                vanilla_detail = "PC-exported reference (BC7)"
            sheet.paste(panel, (x0, panel_y))
            draw.text((x0, panel_y + panel_size + 2), vanilla_label, fill=(20, 20, 20, 255))
            draw.text((x0, panel_y + panel_size + 14), vanilla_detail, fill=(80, 80, 80, 255))

    footer_y = height - footer_h + 4
    draw.text(
        (margin, footer_y),
        "madden_portrait constants are PROVISIONAL (NOT MEASURED), awaiting Wave-0 vanilla export "
        "measurement (Q5/R6).",
        fill=(120, 30, 30, 255),
    )
    draw.text(
        (margin, footer_y + 14),
        "Portrait pipeline plan §2.6; update _PROVISIONAL_MADDEN_* in framing.py when measured.",
        fill=(80, 80, 80, 255),
    )

    output = Path(out_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    sheet.convert("RGB").save(output, format="PNG")
    return output


# --- CLI ------------------------------------------------------------------------------------------
def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m headshots.portrait_converter.framing",
        description="Portrait framing profiles (legacy vs provisional madden_portrait) and a "
                    "side-by-side contact sheet for review.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sheet = sub.add_parser(
        "contact-sheet",
        help="render legacy vs madden_portrait framing panels (plus a vanilla placeholder) to a PNG",
    )
    sheet.add_argument("--out", type=Path, required=True, metavar="FILE", help="output PNG path")
    sheet.add_argument(
        "--source",
        action="append",
        default=[],
        metavar="IMG",
        help="source cutout image (WebP/PNG); repeat for one row per source",
    )
    sheet.add_argument(
        "--vanilla",
        type=Path,
        default=None,
        metavar="IMG",
        help="optional vanilla portrait export for the reference column (omit for a placeholder)",
    )
    sheet.add_argument(
        "--panel-size",
        type=int,
        default=256,
        metavar="N",
        help="square size of each framed panel in pixels (default: 256)",
    )
    sheet.add_argument(
        "--no-vanilla-placeholder",
        action="store_true",
        help="omit the vanilla reference column when --vanilla is not given",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "contact-sheet":
        if not args.source:
            print("[framing] contact-sheet needs at least one --source IMG", file=sys.stderr)
            return 2
        try:
            out = contact_sheet(
                [Path(source) for source in args.source],
                args.out,
                panel_size=args.panel_size,
                vanilla=args.vanilla,
                include_vanilla_placeholder=not args.no_vanilla_placeholder,
                source_labels=[Path(source).name for source in args.source],
            )
        except (OSError, ValueError) as exc:
            print(f"[framing] {exc}", file=sys.stderr)
            return 2
        print(f"[framing] contact sheet written: {out}")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "DEFAULT_FRAME_PROFILE",
    "FRAMING_PROFILES",
    "LEGACY_DEFAULTS",
    "LEGACY_PROFILE_ALIASES",
    "contact_sheet",
    "effective_framing",
    "framing_profile",
    "main",
    "resolve_framing_profile",
]
