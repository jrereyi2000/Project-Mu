"""Shared snapshot player lookup by PresentationId (`pgid`).

Mirrors `pipeline/save_reader/lib.mjs` (`playerRowsByPgid`):
- `Deleted` rows are skipped.
- When a `pgid` has exactly one live (non-`Deleted`, non-`Retired`) row, it wins and any
  `Retired` row(s) sharing that `pgid` are superseded.
- When a `pgid` has no live row and one `Retired` row, that `Retired` row is returned.
- When a `pgid` has 2+ live rows or (0 live and 2+ `Retired` rows), it is ambiguous and
  refused (`on_ambiguous="raise"`) or omitted (`on_ambiguous="skip"`, matching
  `lib.livePlayerRecord` returning `null`).
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple


def _iter_players(players_or_snapshot: Any) -> Iterable[Dict[str, Any]]:
    if isinstance(players_or_snapshot, dict):
        return players_or_snapshot.get("players") or ()
    return players_or_snapshot or ()


def group_players_by_pgid(
    players_or_snapshot: Any,
    *,
    positive_only: bool = False,
) -> Dict[int, Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]]:
    """Group non-`Deleted` snapshot players by `pgid` into `(live_rows, retired_rows)`."""
    grouped: Dict[int, Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]] = {}
    for p in _iter_players(players_or_snapshot):
        if not isinstance(p, dict):
            continue
        pgid = p.get("pgid")
        if pgid is None or (positive_only and pgid <= 0):
            continue
        if p.get("status") == "Deleted":
            continue
        live, retired = grouped.setdefault(pgid, ([], []))
        if p.get("status") == "Retired":
            retired.append(p)
        else:
            live.append(p)
    return grouped


def players_by_pgid(
    players_or_snapshot: Any,
    *,
    positive_only: bool = False,
    on_ambiguous: str = "raise",
    conflicts: Optional[List[Tuple[int, str, int, str]]] = None,
) -> Dict[int, Dict[str, Any]]:
    """Return `{pgid: player}` preferring the single live row over superseded `Retired` rows."""
    if on_ambiguous not in ("raise", "skip"):
        raise ValueError(f"unknown on_ambiguous={on_ambiguous!r}")
    out: Dict[int, Dict[str, Any]] = {}
    for pgid, (live, retired) in group_players_by_pgid(
        players_or_snapshot, positive_only=positive_only
    ).items():
        if len(live) == 1:
            out[pgid] = live[0]
        elif len(live) == 0 and len(retired) == 1:
            out[pgid] = retired[0]
        else:
            kind = "live" if len(live) >= 2 else "retired"
            count = len(live) if len(live) >= 2 else len(retired)
            msg = f"pgid {pgid}: {count} {kind} players"
            if conflicts is not None:
                conflicts.append((pgid, kind, count, msg))
            if on_ambiguous == "raise":
                raise ValueError(msg)
    return out


def superseded_retired_rows(
    players_or_snapshot: Any,
    *,
    positive_only: bool = False,
) -> List[Tuple[int, Dict[str, Any], Dict[str, Any]]]:
    """Return `[(pgid, retired_row, live_row), ...]` for `Retired` rows sharing a `pgid` with a live row."""
    out: List[Tuple[int, Dict[str, Any], Dict[str, Any]]] = []
    for pgid, (live, retired) in group_players_by_pgid(
        players_or_snapshot, positive_only=positive_only
    ).items():
        if live and retired:
            live_row = live[0] if len(live) == 1 else live[-1]
            for ret_row in retired:
                out.append((pgid, ret_row, live_row))
    return out
