"""Combine position tryouts: the save edit (docs/in_progress/POSITION_TRYOUTS_PLAN.md §2.4; PROJECT_SPEC §3.3g).

Builds the save_writer `players` edits for the moved prospects from ``scouting_tryouts.plan``'s candidates: one edit
per player, keyed by pgid, setting both `Position` (the move's `to_position`, through
``pipeline.madden_player_edit.TO_MADDEN_POSITION``) and `PlayerType` (the best archetype at the new position from the
player's ratings, through ``ovr_weights.predict_ovr`` / ``madden_archetype``). A player whose archetype is not a legal
slot for the new position is refused and reported, never written (R2).

``apply(save_path, moves, out_path=None)`` writes the edits through ``pipeline/save_reader/save_writer.mjs`` (list
argv, never a shell) to a NEW save file (the input save is never written; with no out_path the output is
``<save_path>.tryouts``) and then reads that new file back with ``pipeline/save_reader/pc_save_reader.mjs`` to confirm
both fields for every moved player. ``read_back(save_path, moves)`` is the read-back alone. The writer and reader are
injectable for offline tests.
"""
import json
import logging
import os
import subprocess
import tempfile

from engines import ovr_weights as ow
from pipeline import load_save as ls
from pipeline.madden_player_edit import TO_MADDEN_POSITION, madden_archetype

log = logging.getLogger("save_tryouts")

SAVE_READER_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "save_reader")
WRITER = os.path.join(SAVE_READER_DIR, "save_writer.mjs")
READER = os.path.join(SAVE_READER_DIR, "pc_save_reader.mjs")
DEFAULT_SUFFIX = ".tryouts"
SAFETY_SLOTS = ("SS", "FS")


class EditList(list):
    """The writer `players` edits (a list of {"pgid", "set"}), with the refused moves in `.refused`."""

    def __init__(self, edits=(), *, refused=None):
        super().__init__(edits)
        self.refused = list(refused or [])


def _pgid(move):
    value = move.get("pgid")
    if value is None:
        value = move.get("madden_pgid")
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return value


def _rows_lookup(rows):
    """({str(pgid): row}, {prospect_key: row}) for the rows that carry ratings."""
    by_pgid, by_key = {}, {}
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        ratings = row.get("ratings")
        if not isinstance(ratings, dict) or not ratings:
            continue
        pgid = row.get("pgid")
        if pgid is None:
            pgid = row.get("madden_pgid")
        if pgid is not None:
            by_pgid[str(pgid)] = row
        key = row.get("prospect_key")
        if key:
            by_key[key] = row
    return by_pgid, by_key


def _ratings_for(move, by_pgid, by_key):
    ratings = move.get("ratings")
    if isinstance(ratings, dict) and ratings:
        return ratings
    pgid = _pgid(move)
    if pgid is not None:
        row = by_pgid.get(str(pgid))
        if row is not None:
            return row["ratings"]
    key = move.get("prospect_key")
    if key and key in by_key:
        return by_key[key]["ratings"]
    return None


def _destination(move, weights, ratings):
    """(madden_position, predicted_archetype or None) for the move's to_position."""
    raw = move.get("to_position")
    if not raw:
        return None, None
    pos = str(raw).upper()
    if pos == "S":
        # S is not a slot key: a safety move is graded at both SS and FS and the better kept (as the rule does).
        best = None
        if ratings:
            for slot in SAFETY_SLOTS:
                legal = [a for a in ((weights.get("slots") or {}).get(slot) or ()) if a]
                if not legal:
                    continue
                try:
                    grade, archetype = ow.predict_ovr(weights, slot, ratings)
                except (KeyError, ValueError):
                    continue
                if best is None or grade > best[0]:
                    best = (grade, slot, archetype)
        if best is not None:
            return best[1], best[2]
        return TO_MADDEN_POSITION.get("S", "S"), None
    return TO_MADDEN_POSITION.get(pos, pos), None


def edits_for(moves, *, weights=None, rows=None, refused=None, log_fn=None):
    """The save_writer `players` edits for the moved prospects, keyed by pgid.

    `moves` are the tryout candidates from ``scouting_tryouts.plan`` (pgid, to_position, optionally ratings) or dicts
    with `ratings` (or an explicit `player_type` / `archetype`). With `rows` (the plan's rows), a move without its own
    ratings is matched to its row by pgid or prospect_key for the ratings. A move whose archetype is not a legal slot
    for its new position, or that has no pgid / ratings / legal position, is refused: it is left out of the edits and
    reported in the returned EditList's `.refused` (and appended to `refused` when a list is passed)."""
    weights = weights or ow.load_weights()
    refused = refused if refused is not None else []
    say = log_fn if log_fn is not None else log.warning
    by_pgid, by_key = _rows_lookup(rows)

    edits = EditList(refused=refused)
    seen = set()

    def refuse(move, pgid, reason, archetype=None):
        entry = {"pgid": pgid, "name": move.get("name"), "to_position": move.get("to_position"),
                 "archetype": archetype, "reason": reason}
        refused.append(entry)
        say(f"tryout save edit refused: {move.get('name') or pgid}: {reason}")

    for move in moves or ():
        if not isinstance(move, dict):
            continue
        pgid = _pgid(move)
        if pgid is None:
            refuse(move, None, "no pgid")
            continue
        if pgid in seen:
            refuse(move, pgid, "duplicate move for pgid")
            continue
        ratings = _ratings_for(move, by_pgid, by_key)
        madden_position, predicted = _destination(move, weights, ratings)
        if not madden_position:
            refuse(move, pgid, "no to_position")
            continue

        explicit_type = move.get("PlayerType") or move.get("player_type")
        explicit_text = move.get("archetype")
        player_type = None
        if explicit_type:
            player_type = explicit_type
        elif explicit_text:
            player_type = madden_archetype(weights, madden_position, explicit_text)
            if not player_type:
                refuse(move, pgid, f"no Madden archetype for {explicit_text!r} at {madden_position}")
                continue
        elif predicted is not None:
            # the archetype madden_archetype resolves for the predicted slot (Mu's own name mapping)
            player_type = madden_archetype(weights, madden_position, ls.archetype(predicted)) or predicted
        else:
            if not ratings:
                refuse(move, pgid, f"no ratings to derive the {madden_position} archetype")
                continue
            try:
                _grade, predicted = ow.predict_ovr(weights, madden_position, ratings)
            except (KeyError, ValueError) as e:
                refuse(move, pgid, f"cannot grade {madden_position} archetype: {e}")
                continue
            player_type = madden_archetype(weights, madden_position, ls.archetype(predicted)) or predicted

        legal = [a for a in ((weights.get("slots") or {}).get(madden_position) or ()) if a]
        if not legal:
            refuse(move, pgid, f"position {madden_position} has no legal archetype slots", player_type)
            continue
        if player_type not in legal:
            refuse(move, pgid, f"archetype {player_type!r} is not a legal slot for {madden_position} "
                               f"(legal: {', '.join(legal)})", player_type)
            continue

        seen.add(pgid)
        edits.append({"pgid": pgid, "set": {"Position": madden_position, "PlayerType": player_type}})
    edits.refused = refused
    return edits


def writable_edits(edits):
    """Yield (pgid, fields) for every writable player edit in an ``edits_for`` result, without exposing the
    EditList internals: each item is the writer's ``{"pgid", "set"}`` shape, with a copy of its fields. Moves that
    ``edits_for`` refused are not yielded (they stay in ``edits.refused``)."""
    for edit in edits or ():
        if not isinstance(edit, dict) or edit.get("pgid") is None:
            continue
        fields = edit.get("set")
        if not isinstance(fields, dict) or not fields:
            continue
        yield edit["pgid"], dict(fields)


def _default_writer(save_path, edits_doc, out_path):
    """Write the edits document through save_writer.mjs with a list argv (no shell)."""
    with tempfile.TemporaryDirectory(prefix="mu-tryouts-") as tmp:
        edits_path = os.path.join(tmp, "edits.json")
        with open(edits_path, "w") as fh:
            json.dump(edits_doc, fh)
        res = subprocess.run(
            ["node", WRITER, os.fspath(save_path), edits_path, "--out", os.fspath(out_path)],
            capture_output=True, text=True, timeout=1800)
    if res.returncode != 0:
        raise RuntimeError(f"save_writer refused or read-back failed: "
                           f"{(res.stderr or res.stdout).strip()[-2000:]}")


def _default_reader(save_path):
    """Read the save with pc_save_reader.mjs (a list argv, no shell) and return its snapshot dict."""
    res = subprocess.run(["node", READER, os.fspath(save_path)], capture_output=True, text=True, timeout=1800)
    if res.returncode != 0:
        raise RuntimeError(f"pc_save_reader.mjs failed: {res.stderr.strip()[-500:]}")
    return json.loads(res.stdout)


def _players_by_pgid(snapshot):
    out = {}
    for player in (snapshot or {}).get("players") or []:
        pgid = player.get("pgid")
        if pgid is not None:
            out[str(pgid)] = player
    return out


def _verify_snapshot(snapshot, edits):
    """Compare both fields of every edit against a reader snapshot. Returns (verified, mismatches)."""
    by_pgid = _players_by_pgid(snapshot)
    mismatches = []
    fields = {"Position": "position", "PlayerType": "archetype"}
    for edit in edits:
        pgid = edit["pgid"]
        player = by_pgid.get(str(pgid))
        if player is None:
            mismatches.append(f"pgid {pgid}: not in the save")
            continue
        for field, want in (edit.get("set") or {}).items():
            key = fields.get(field, field)
            got = player.get(key)
            if got != want:
                mismatches.append(f"pgid {pgid} {field}: wrote {want}, read {got}")
    return not mismatches, mismatches


def read_back(save_path, moves, *, weights=None, rows=None, reader=None, log_fn=None):
    """Read `save_path` back with pc_save_reader.mjs and confirm Position and PlayerType for every moved player.

    Returns {"verified": bool, "mismatches": [str, ...]}. `moves` are checked through the same expectations
    `edits_for` builds, so an illegal archetype is a refused move (not checked)."""
    edits = edits_for(moves, weights=weights, rows=rows, log_fn=log_fn)
    if not edits:
        return {"verified": True, "mismatches": []}
    snapshot = (reader or _default_reader)(os.fspath(save_path))
    verified, mismatches = _verify_snapshot(snapshot, edits)
    return {"verified": verified, "mismatches": mismatches}


def apply(save_path, moves, out_path=None, *, weights=None, rows=None, writer=None, reader=None, log_fn=None):
    """Write the tryout edits for `moves` into a NEW save and read both fields back.

    Never writes the input save: `out_path` defaults to `<save_path>.tryouts` and may not equal the input. Returns
    {"written", "verified", "mismatches", "out_path"}; `written` is the number of player edits written (0 writes
    nothing). Refused moves (an illegal archetype, no ratings/pgid) are logged and left out."""
    input_path = os.fspath(save_path)
    out = os.fspath(out_path) if out_path is not None else input_path + DEFAULT_SUFFIX
    if os.path.abspath(out) == os.path.abspath(input_path):
        raise ValueError("out_path must not be the input save (the input save is never written)")
    edits = edits_for(moves, weights=weights, rows=rows, log_fn=log_fn)
    if not edits:
        return {"written": 0, "verified": True, "mismatches": [], "out_path": None}
    (writer or _default_writer)(input_path, {"players": list(edits)}, out)
    snapshot = (reader or _default_reader)(out)
    verified, mismatches = _verify_snapshot(snapshot, edits)
    return {"written": len(edits), "verified": verified, "mismatches": mismatches, "out_path": out}
