"""
The spoken register: people by first name, picks said out loud (VOICE_REGISTER_AND_FACT_GATE_PLAN §2.1).

A GM's line was repeating the fact sheet's own database register — "CB Tariq Woolen 86", "2027 R2 (CAR)" —
because the writer prompts were handed `asset_label`/`pick_label`, the labels the Madden instructions need.
JR's rule (plan D1/D3): a man on the phone names people by first name, and says a pick the way he would out
loud. The precise forms stay where they belong, in `gm_trade_engine.asset_label`/`pick_label`/`steps_text`,
which JR follows in Madden.

Pure functions, no imports beyond `re`. Callers still own the books: a pick's team ids become abbrs in
`gm_negotiation`/`gm_talks` before they reach `spoken_pick`, which takes the pick as it is spoken.
"""
import re

# Appended to the writer prompts (gm_writer._line_prompt, inbox voice.prompt): two sentences, no samples to copy,
# and it never says "JR" — the GM is talking to a man, not to the operator.
SPOKEN_RULE = ("Refer to people by first name only; use the last name only when two men share a first name. "
               "Say a pick the way you would out loud — \"your 2028 first\", \"a third\" — never a table entry.")

ROUND_WORDS = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh"}

# A name's generational suffix is not the last name: "Marvin Harrison Jr." is a Harrison.
_SUFFIXES = {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv"}
_WS = re.compile(r"\s+")


def _clean(full):
    return _WS.sub(" ", str(full or "")).strip()


def spoken_name(full, taken=()):
    """'Amon-Ra St. Brown' -> 'Amon-Ra'; 'T.J. Watt' -> 'T.J.'; 'Marvin Harrison Jr.' -> 'Marvin'. A first name
    that also belongs to someone else in `taken` stays first + last ('Josh Allen', 'Josh Jacobs'), so a man
    hearing "Josh" knows which Josh. The player himself in `taken` does not make his own name ambiguous."""
    name = _clean(full)
    if not name:
        return ""
    first = name.split(" ", 1)[0]
    for other in taken or ():
        o = _clean(other)
        if not o or o.casefold() == name.casefold():
            continue
        if o.split(" ", 1)[0].casefold() == first.casefold():
            parts = name.split(" ")
            while len(parts) > 1 and parts[-1].casefold() in _SUFFIXES:
                parts.pop()
            return " ".join(parts)
    return first


def _round_word(round_):
    try:
        n = int(round_)
    except (TypeError, ValueError):
        return f"round {round_}"
    return ROUND_WORDS.get(n) or f"round {n}"


def spoken_pick(pick, whose, origin=None, round_only=False):
    """A pick said out loud, from a `(season, round, origin_abbr)` tuple. whose in {'mine', 'yours', 'theirs'}:
    'my 2028 first' / 'your 2027 third' / 'their 2026 second'. `round_only` drops the year ('my third', for when
    the year is not in play). `origin` is the club that presently holds the pick; when that is not the club that
    originally owned it, the pick says so — 'your 2028 first (via NE)' — because a traded pick's origin is a real
    fact. An unknown round falls back to 'round <n>' rather than raising."""
    try:
        season, round_, orig = pick
    except (TypeError, ValueError):
        return ""                        # no pick, no words
    poss = {"mine": "my", "yours": "your", "theirs": "their"}.get(whose, "their")
    word = _round_word(round_)
    if round_only:
        return f"{poss} {word}"
    via = ""
    holder, source = _clean(origin), _clean(orig)
    if holder and source and holder.casefold() != source.casefold():
        via = f" (via {source})"
    return f"{poss} {season} {word}{via}"
