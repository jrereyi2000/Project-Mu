"""Complete Madden pilot screen-to-kind taxonomy extending vision_bench.KIND_BY_SCREEN.

Covers all 65 screens in ``tools/madden_pilot/catalog.json``, all 14 ``catalog["unknowns"]``
signatures, unmatched ``UNKNOWN`` frames, and presentation gameplay captures while preserving
exact parity with ``tools.madden_pilot.vision_bench.KIND_BY_SCREEN``.
"""
from __future__ import annotations

from typing import Any

from tools.madden_pilot.screens import UNKNOWN, load_catalog
from tools.madden_pilot.vision import SCREEN_KINDS
from tools.madden_pilot.vision_bench import KIND_BY_SCREEN

PILOT_KINDS: tuple[str, ...] = tuple(SCREEN_KINDS) + ("unknown",)

# Complete mappings for the 31 catalog screens omitted from vision_bench.KIND_BY_SCREEN.
EXTRA_SCREEN_KINDS: dict[str, str] = {
    # Gameplay / pregame / live play
    "GAME_KICKOFF": "gameplay",
    "GAME_KICKOFF_RECEIVE": "gameplay",
    "GAME_PLAY_CALL": "gameplay",
    "GAME_PLAY_MODES": "gameplay",
    "GAME_PREGAME_PIVOT": "gameplay",
    "GAME_PREGAME_PRIMETIME": "gameplay",
    "GAME_PREGAME_READY": "gameplay",
    "PENALTY": "gameplay",
    "SIM_LIVE": "gameplay",
    # Pause / supersim overlays
    "PAUSE_MENU": "pause_menu",
    "SUPERSIM_MENU": "pause_menu",
    "SUPERSIM_JUMP_FORWARD": "pause_menu",
    # Menus, lists, roster/edit/draft/scouting views
    "DRAFT_BOARD": "menu",
    "DRAFT_CLASS_FILES": "menu",
    "DRAFT_CLASS_MENU": "menu",
    "INJURY_LIST": "menu",
    "PLAYER_CARD": "menu",
    "PLAYER_EDIT": "menu",
    "PLAYER_EDIT_APPEARANCE": "menu",
    "PLAY_SEASON_GAME_FLYOUT": "menu",
    "ROSTER_LIST": "menu",
    "SCOUTING_BOARD": "menu",
    "USER_TEAMS": "menu",
    "USER_TEAM_ACTIONS": "menu",
    # Loading / progress / patching completion
    "DRAFT_CLASS_PROGRESS": "loading",
    "FRANCHISE_PATCHING_SUCCESS": "loading",
    # Dialogs / confirmations / modals
    "LEAGUE_SUCCESS_DIALOG": "dialog",
    "PLAYER_EDIT_EXIT": "dialog",
    "QUIT_GAME_CONFIRM": "dialog",
    "RESUME_GAME_PROMPT": "dialog",
    # Non-franchise music/other
    "EA_MUSIC": "other",
}

FULL_KIND_BY_SCREEN: dict[str, str] = {**KIND_BY_SCREEN, **EXTRA_SCREEN_KINDS}

# Non-catalog step filename stems observed in data/pilot_runs.
NON_CATALOG_STEM_KINDS: dict[str, str] = {
    "PRACTICE_TYPE": "unknown",
    "COVERED": "unknown",
    "look": "unknown",
    "mmc_pack_error": "unknown",
}


def validate_label_map(catalog: dict[str, Any] | None = None) -> dict[str, str]:
    """Validate that FULL_KIND_BY_SCREEN matches vision_bench and covers every catalog screen."""
    cat = catalog or load_catalog()
    screens = set((cat.get("screens") or {}).keys())

    overlap = set(KIND_BY_SCREEN) & set(EXTRA_SCREEN_KINDS)
    if overlap:
        raise ValueError(f"EXTRA_SCREEN_KINDS duplicates KIND_BY_SCREEN entries: {sorted(overlap)}")

    for name, kind in KIND_BY_SCREEN.items():
        if FULL_KIND_BY_SCREEN.get(name) != kind:
            raise ValueError(f"KIND_BY_SCREEN parity mismatch for {name}: {kind!r}")

    missing = screens - set(FULL_KIND_BY_SCREEN)
    if missing:
        raise ValueError(f"Unmapped catalog screens: {sorted(missing)}")

    extra = set(FULL_KIND_BY_SCREEN) - screens
    if extra:
        raise ValueError(f"Mapped screens absent from catalog.json: {sorted(extra)}")

    bad_kinds = {
        f"{name}:{kind}"
        for name, kind in FULL_KIND_BY_SCREEN.items()
        if kind not in PILOT_KINDS or kind == "unknown"
    }
    if bad_kinds:
        raise ValueError(f"Invalid catalog kind assignments: {sorted(bad_kinds)}")

    return dict(FULL_KIND_BY_SCREEN)


def screen_to_kind(screen: str | None, *, default: str = "unknown") -> str:
    """Return the canonical pilot kind for a catalog screen or UNKNOWN stem."""
    if not screen or screen == UNKNOWN:
        return "unknown"
    if screen in FULL_KIND_BY_SCREEN:
        return FULL_KIND_BY_SCREEN[screen]
    if screen in NON_CATALOG_STEM_KINDS:
        return NON_CATALOG_STEM_KINDS[screen]
    return default
