"""The Game Center box's two cases (PRESSER_HISTORY_PLAN §2.6, §4, U4).

Offline source guards, `tests/test_ui_type_scale.py`'s style: they read the module as text and assert
that the box still offers the podium while JR can walk the presser, and becomes the quiet
`Read the Week N presser` link to `#press-<id>` (with `All pressers`) once it is published. No browser,
no database, nothing run.

Run: pytest -m "not integration" tests/test_press_history_entry.py
"""

from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "Mu_Network" / "src"
GAME_CENTER = SRC / "components" / "franchise" / "GameCenterModule.tsx"
PRESS_VIEW = SRC / "components" / "press" / "PressView.tsx"

# `font-size: 12px`, `font: 600 12px ...`, `fontSize: 12`, `text-[12px]` — the same literals
# test_ui_type_scale.py rejects outside index.css's :root.
PX_FONT = re.compile(
    r"(?:font-size\s*:\s*[^;}]*?(?<![\w.])\d+(?:\.\d+)?px"
    r"|(?<![-\w])font\s*:\s*[^;}]*?(?<![\w.])\d+(?:\.\d+)?px"
    r"|fontSize\s*:\s*\"?\d+(?:\.\d+)?(?:px)?\"?"
    r"|\btext-\[(?:length:)?\d+(?:\.\d+)?px\])"
)


def _source(path=GAME_CENTER):
    """The file's text, with `//` and block comments blanked so commented examples don't count."""
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"(?<!:)//[^\n]*", "", text)


def test_the_published_case_is_a_link_to_the_presser_page():
    """A CLOSED presser reads `Read the Week N presser` and points at `#press-<id>`."""
    src = _source()
    assert 'href={`#press-${pressConference.id}`}' in src, (
        "GameCenterModule.tsx: the read box does not link to `#press-<id>`"
    )
    assert "Read the Week {pressConference.week} presser" in src, (
        "GameCenterModule.tsx: the read link's label is not `Read the Week N presser`"
    )
    assert '"read"' in src, "GameCenterModule.tsx: no `read` case in the box"


def test_the_podium_case_keeps_its_button():
    """SCHEDULED / LIVE / REVIEW still opens the Press Conference panel."""
    src = _source()
    assert "Go to the podium" in src, "GameCenterModule.tsx: the podium button is gone"
    assert "setPodiumOpen(true)" in src, "GameCenterModule.tsx: the podium button no longer opens the panel"


def test_presser_mode_is_imported_and_the_old_check_is_gone():
    """The box asks `PressView.presserMode`; the hand-rolled status list is gone (D1)."""
    src = _source()
    assert "import { presserMode, STATUS_LABEL } from \"../press/PressView\";" in src, (
        "GameCenterModule.tsx: `presserMode` and `STATUS_LABEL` must come from ../press/PressView"
    )
    assert "presserMode(pressConference)" in src, "GameCenterModule.tsx: presserMode is imported but never called"
    assert "podiumReady" not in src, "GameCenterModule.tsx: the old `podiumReady` check is still there"
    assert "controller === \"USER\"" not in src, (
        "GameCenterModule.tsx: the user-team guard belongs in presserMode, not the module"
    )


def test_podium_statuses_is_declared_once_in_the_app():
    """`PODIUM_STATUSES` lives in PressView.tsx only, so the box and the panel can't drift."""
    owners = [p for p in SRC.rglob("*") if p.is_file() and p.suffix in {".ts", ".tsx"}
              and "PODIUM_STATUSES" in p.read_text(encoding="utf-8")]
    assert owners == [PRESS_VIEW], (
        "PODIUM_STATUSES must be declared once, in PressView.tsx; found in: "
        + ", ".join(str(p.relative_to(ROOT)) for p in owners)
    )
    assert "export const PODIUM_STATUSES" in PRESS_VIEW.read_text(encoding="utf-8"), (
        "PressView.tsx: PODIUM_STATUSES is not exported"
    )


def test_the_box_carries_the_archive_doorway():
    """Every box state carries `All pressers` (D7), and the read box is the quiet variant."""
    src = _source()
    assert 'href="#press"' in src and ">All pressers</a>" in src, (
        "GameCenterModule.tsx: the box is missing the `All pressers` link to #press"
    )
    assert '.gc-podium.read { background: var(--white); border-left-color: var(--gray-100); }' in src, (
        "GameCenterModule.tsx: the published box has no quiet style"
    )
    assert ".gc-podium-actions" in src and ".gc-podium-all" in src, (
        "GameCenterModule.tsx: the action column or the archive link has no style"
    )


def test_no_literal_px_font_size_was_added():
    """Every size in the module is a --fs-* rung (test_ui_type_scale.py enforces the floor app-wide)."""
    bad = [m.group(0).strip() for m in PX_FONT.finditer(_source())]
    assert not bad, (
        "GameCenterModule.tsx: literal px font sizes (use var(--fs-*)): " + "; ".join(bad)
    )
