"""The type-scale and container invariants for `Mu_Network/src` (UI_TYPE_AND_CONTAINER_PLAN §2.8).

Offline source checks, no browser and no database: they read `Mu_Network/src/**` and assert that the
plan's five rules still hold, so a future type bump is one edit to the ladder in `index.css` rather
than 700 rules again.

Rules:
1. No `font-size:` / `font:` declaration carries a literal px size below the 10 px floor.
2. Every literal px font size is one of the 19 ladder rungs.
3. No literal font size appears outside `index.css`'s `:root` block: candidates use `var(--fs-*)`,
   including TSX inline `fontSize:` and Tailwind `text-[Npx]`.
4. `index.css` has the 1080 px and 900 px shell blocks, the shared containers use the container
   tokens, and no 1240/1356/1380/1440/1480 px container literal remains.
5. `--text-muted`, `--red-text` and `--gray-100` clear 4.5:1 against their paper/table-head
   backgrounds, computed from the hex values in `:root`.

Run: pytest -m "not integration" tests/test_ui_type_scale.py
"""

from pathlib import Path
import re
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "Mu_Network" / "src"
INDEX_CSS = SRC / "index.css"

LADDER = (10, 11, 12, 13, 14, 15, 16, 18, 20, 22, 24, 28, 32, 36, 40, 44, 48, 64, 104)
LADDER_SET = set(LADDER)

# The container widths the plan replaced with --container / --container-narrow.
BANNED_CONTAINERS = (1240, 1356, 1380, 1440, 1480)

PX = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)px\b")
FONT_SIZE = re.compile(r"font-size\s*:\s*([^;}]+)")
FONT_SHORTHAND = re.compile(r"(?<![-\w])font\s*:\s*([^;}]+)")
FS_TOKEN = re.compile(r"--fs-[\w-]+\s*:\s*([^;}]+)")
FONT_SIZE_JS = re.compile(r"fontSize\s*:\s*([^,}\n]+)")
BARE_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
TAILWIND_SIZE = re.compile(r"\btext-\[(?:length:)?(\d+(?:\.\d+)?)px\]")
MEDIA_MAX_WIDTH = re.compile(r"@media\s*\(\s*max-width\s*:\s*(\d+)px\s*\)")
BANNED_MAX_WIDTH = re.compile(r"max-width\s*:\s*(\d+(?:\.\d+)?)\s*px")
ROOT_TOKEN = re.compile(r"(--[\w-]+)\s*:\s*(#[0-9a-fA-F]{3,8})\b")


class FontSize(NamedTuple):
    """One literal px font size, with the offset into the (comment-stripped) source."""

    path: Path
    line: int
    value: float
    offset: int


def _source_files():
    """Every file the plan's sweep touched, in a stable order."""
    suffixes = {".css", ".tsx", ".ts"}
    return sorted(p for p in SRC.rglob("*") if p.is_file() and p.suffix in suffixes)


def _strip_comments(text, js):
    """Blank comments while keeping every offset and newline, so line numbers still line up."""
    def blank(match):
        return re.sub(r"[^\n]", " ", match.group(0))

    text = re.sub(r"/\*.*?\*/", blank, text, flags=re.S)
    if js:
        # `//` line comments, but leave URLs (`http://`) alone.
        text = re.sub(r"(?<!:)//[^\n]*", blank, text)
    return text


def _line_of(text, offset):
    return text.count("\n", 0, offset) + 1


def _font_sizes():
    """Every literal px font size in the source tree: CSS, inline TSX `fontSize`, Tailwind classes."""
    found = []

    for path in _source_files():
        text = path.read_text(encoding="utf-8")
        js = path.suffix in {".tsx", ".ts"}
        clean = _strip_comments(text, js)

        # CSS declarations (including the CSS-in-<style> blocks inside .tsx modules).
        for pattern in (FONT_SIZE, FONT_SHORTHAND, FS_TOKEN):
            for decl in pattern.finditer(clean):
                for px in PX.finditer(decl.group(1)):
                    offset = decl.start(1) + px.start(1)
                    found.append(
                        FontSize(path, _line_of(clean, offset), float(px.group(1)), offset)
                    )

        if not js:
            continue

        # Inline React styles: `fontSize: "12px"`, `fontSize: 12` (React treats bare numbers as px).
        for decl in FONT_SIZE_JS.finditer(clean):
            value = decl.group(1).strip().strip("\"'")
            px = PX.search(value)
            if px:
                offset = decl.start(1) + decl.group(1).find(px.group(0))
                found.append(FontSize(path, _line_of(clean, offset), float(px.group(1)), offset))
            elif BARE_NUMBER.fullmatch(value):
                found.append(
                    FontSize(path, _line_of(clean, decl.start(1)), float(value), decl.start(1))
                )

        # Tailwind arbitrary sizes: `text-[12px]` / `text-[length:12px]`.
        for decl in TAILWIND_SIZE.finditer(clean):
            found.append(
                FontSize(
                    path,
                    _line_of(clean, decl.start(1)),
                    float(decl.group(1)),
                    decl.start(1),
                )
            )

    return found


def _format(found):
    lines = [f"  {s.path.relative_to(ROOT)}:{s.line}: {s.value:g}px" for s in found[:12]]
    if len(found) > 12:
        lines.append(f"  … and {len(found) - 12} more")
    return "\n".join(lines)


def _root_span(css):
    """(start, end) offsets of the `:root { ... }` block, including its braces."""
    match = re.search(r":root\s*\{", css)
    assert match, f"{INDEX_CSS}: no :root block"
    depth = 1
    i = match.end()
    while i < len(css) and depth:
        if css[i] == "{":
            depth += 1
        elif css[i] == "}":
            depth -= 1
        i += 1
    assert depth == 0, f"{INDEX_CSS}: :root block is not closed"
    return match.start(), i


def _relative_luminance(hex_colour):
    raw = hex_colour.lstrip("#")
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    assert len(raw) >= 6, f"{INDEX_CSS}: bad hex colour {hex_colour!r}"
    channels = [int(raw[i : i + 2], 16) / 255 for i in (0, 2, 4)]

    def linear(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (linear(c) for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_ratio(foreground, background):
    a = _relative_luminance(foreground)
    b = _relative_luminance(background)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def test_no_font_size_below_the_floor():
    """Rule 1: no font declaration sizes text under 10 px."""
    bad = [s for s in _font_sizes() if s.value < 10]
    assert not bad, (
        "font declarations below the 10px floor (use --fs-10 or larger):\n" + _format(bad)
    )


def test_every_literal_size_is_a_ladder_rung():
    """Rule 2: every literal px font size is one of the 19 rungs."""
    bad = [s for s in _font_sizes() if s.value not in LADDER_SET]
    assert not bad, (
        "font sizes off the ladder; use one of "
        + ", ".join(str(v) for v in LADDER)
        + "px:\n"
        + _format(bad)
    )


def test_no_literal_font_size_outside_root():
    """Rule 3: outside `index.css`'s :root every declaration names var(--fs-*)."""
    css = INDEX_CSS.read_text(encoding="utf-8")
    root_start, root_end = _root_span(css)
    outside = [
        s
        for s in _font_sizes()
        if not (s.path == INDEX_CSS and root_start <= s.offset <= root_end)
    ]
    assert not outside, (
        "literal font sizes outside index.css :root (use var(--fs-*)):\n" + _format(outside)
    )


def test_shell_breakpoints_and_container_tokens():
    """Rule 4: the 1080/900 px shell blocks and the container tokens are in place."""
    css = INDEX_CSS.read_text(encoding="utf-8")
    breakpoints = {int(v) for v in MEDIA_MAX_WIDTH.findall(css)}
    assert 1080 in breakpoints, f"{INDEX_CSS}: no @media (max-width: 1080px) shell block"
    assert 900 in breakpoints, f"{INDEX_CSS}: no @media (max-width: 900px) shell block"

    assert "var(--container)" in css, f"{INDEX_CSS}: shared containers do not use var(--container)"
    assert "var(--container-narrow)" in css, (
        f"{INDEX_CSS}: narrow containers do not use var(--container-narrow)"
    )

    banned = []
    for path in _source_files():
        text = path.read_text(encoding="utf-8")
        clean = _strip_comments(text, path.suffix in {".tsx", ".ts"})
        for decl in BANNED_MAX_WIDTH.finditer(clean):
            value = float(decl.group(1))
            if value in BANNED_CONTAINERS:
                banned.append(
                    f"  {path.relative_to(ROOT)}:{_line_of(clean, decl.start(1))}: "
                    f"max-width: {value:g}px"
                )
    assert not banned, (
        "literal container max-widths remain (use var(--container) / var(--container-narrow)):\n"
        + "\n".join(banned)
    )


def test_text_tokens_clear_aa_contrast():
    """Rule 5: the muted and red text tokens clear 4.5:1 on paper and the table-head grey."""
    css = INDEX_CSS.read_text(encoding="utf-8")
    root_start, root_end = _root_span(css)
    tokens = dict(ROOT_TOKEN.findall(css[root_start:root_end]))
    for name in ("--paper", "--gray-100", "--text-muted", "--red-text"):
        assert name in tokens, f"{INDEX_CSS}: :root is missing {name}"

    pairs = (
        ("--text-muted", "--paper"),
        ("--red-text", "--paper"),
        ("--text-muted", "--gray-100"),
    )
    failures = []
    for fg, bg in pairs:
        ratio = _contrast_ratio(tokens[fg], tokens[bg])
        if ratio < 4.5:
            failures.append(
                f"  {INDEX_CSS}: contrast({fg} {tokens[fg]}, {bg} {tokens[bg]}) = "
                f"{ratio:.2f}:1 < 4.5:1"
            )
    assert not failures, "text tokens below AA:\n" + "\n".join(failures)
