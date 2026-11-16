"""The podium panel's source guard for the approve response's `effects_note` (P8-09 follow-up; board M-1802).

Offline only: it reads `PressConferencePanel.tsx`, `types/press.ts` and the CSS const in the panel as text — no
browser, no database, no network, no model call. `Mu_Network` has no component-test harness (no vitest, no
testing-library), so this follows the repo's other UI guards (`test_press_archive_ui.py`) and pins the wiring
a browser walk would otherwise be needed to see.

Why it exists: `server/press_api.py` (`de61ea1c`, merged `60b069cf`) now answers an approve with an optional
`effects_note` naming a part that failed or outlived `PRESS_EFFECTS_WAIT_S`. Before this batch the panel read
only the two flags, so a failed or still-running part was published silently.

Rules:
1. `PressApproveResponse.effects_note` is `string | null` in `types/press.ts`.
2. The panel keeps the note in its own state and sets it from `res.effects_note` on approve — it is never folded
   into `approveNotice`, whose answer must stay a function of the two flags alone.
3. The panel renders the note only when it is present, in a quiet warning style (`pc-note`), beside the notice.
4. `approveNotice` still takes exactly two booleans and still returns the same four sentences, so the flags'
   behaviour is unchanged by the note.

Run: pytest -m "not integration" tests/test_press_panel_note.py
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "Mu_Network" / "src"
PANEL = SRC / "components" / "franchise" / "PressConferencePanel.tsx"
TYPES = SRC / "types" / "press.ts"


def _text(path):
    assert path.exists(), f"{path} is missing"
    return path.read_text(encoding="utf-8")


def _flat(src):
    """Source with runs of whitespace collapsed, so a guard can name a whole JSX expression."""
    return " ".join(src.split())


def test_the_approve_response_types_the_note():
    """Rule 1: the type the panel reads is declared, as a nullable string."""
    types = _text(TYPES)
    block = types.split("export type PressApproveResponse = {", 1)
    assert len(block) == 2, "PressApproveResponse is missing from types/press.ts"
    body = block[1].split("};", 1)[0]
    assert "effects_note: string | null;" in _flat(body)
    assert "effects_started: boolean;" in _flat(body)
    assert "wakeup_started: boolean;" in _flat(body)


def test_the_panel_sets_the_note_from_the_response():
    """Rule 2: the note is its own state, filled from `res.effects_note` in `approve`."""
    flat = _flat(_text(PANEL))
    assert "const [effectsNote, setEffectsNote] = useState<string | null>(null);" in flat
    assert "setEffectsNote(res.effects_note ?? null);" in flat
    # It is set from the response, not derived from, or merged into, the notice.
    assert "setNotice(approveNotice(res.effects_started, res.wakeup_started));" in flat
    assert "approveNotice(res.effects_started, res.wakeup_started, res.effects_note)" not in flat


def test_the_panel_renders_the_note_only_when_present():
    """Rule 3: a quiet warning line, rendered conditionally beside the notice."""
    flat = _flat(_text(PANEL))
    assert '{effectsNote && <p className="pc-note" role="status">{effectsNote}</p>}' in flat
    # Beside the notice, on its own line: the note is not what the `fr-ok` notice says.
    assert '{notice && <p className="fr-ok" role="status">{notice}</p>} {effectsNote && <p className="pc-note"' in flat
    assert "setEffectsNote(null)" not in flat.replace("setEffectsNote(res.effects_note ?? null)", "")


def test_the_note_style_is_quiet_not_an_error():
    """Rule 3: `pc-note` exists in the panel's own stylesheet and is the amber warning, not `fr-warn`'s red."""
    panel = _text(PANEL)
    css = panel.split("export const PRESS_CSS = `", 1)[1].split("`;", 1)[0]
    rule = [line for line in css.splitlines() if line.startswith(".pc-note {")]
    assert len(rule) == 1, "PRESS_CSS must carry exactly one .pc-note rule"
    assert "background: #fff4d6" in rule[0]
    assert "border-left: 3px solid #e0a800" in rule[0]


def test_approve_notice_still_reads_only_the_two_flags():
    """Rule 4: the fix is additive — the notice's signature and its four sentences are unchanged."""
    flat = _flat(_text(PANEL))
    assert "export function approveNotice(effectsStarted: boolean, wakeupStarted: boolean): string {" in flat
    assert "if (effectsStarted && wakeupStarted) {" in flat
    assert '"Published. The reporters\' verdicts and the beat writers\' wakeup are running in the background."' in flat
    assert 'if (effectsStarted) return "Published. The reporters\' verdicts are running in the background.";' in flat
    assert 'if (wakeupStarted) return "Published. The beat writers\' wakeup is running in the background.";' in flat
    assert 'return "Published.";' in flat
