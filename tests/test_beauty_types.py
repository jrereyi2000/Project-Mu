from collections import Counter

from headshots import beauty_types
from tools import likeness


def test_every_type_is_complete():
    assert len(beauty_types.TYPES) >= 15
    for key, spec in beauty_types.TYPES.items():
        assert spec["weight"] > 0, key
        assert spec["phrase"] and spec["symmetry"] and spec["expression"] and spec["makeup"], key
        assert spec["bias"], key
        assert beauty_types.bias(key, "jaw", "ordinary") > 0


def test_draw_covers_the_bank():
    import random
    rng = random.Random("beauty")
    seen = Counter(beauty_types.draw(rng) for _ in range(600))
    assert len(seen) == len(beauty_types.TYPES)


def test_pin_and_unknown_type():
    m = likeness.draw("beauty-pin", persona="woman", age=20, pins={"beauty": "sultry"})
    assert m["beauty"] == "sultry"
    assert "sultry" in m["beauty_phrase"]
    try:
        likeness.draw("beauty-bad", persona="woman", pins={"beauty": "nope"})
    except ValueError:
        return
    raise AssertionError("unknown beauty type did not raise")


def test_high_beauty_keeps_the_type_phrase_and_symmetry():
    m = likeness.draw("beauty-attr", persona="woman", age=20,
                      pins={"beauty": "editorial", "attractiveness": 10})
    text = likeness.prompt(m)
    assert "high-fashion editorial beauty" in text
    assert m["symmetry"] == beauty_types.TYPES["editorial"]["symmetry"]


def test_man_keeps_anchor_but_gets_expression():
    m = likeness.draw("beauty-man", persona="man", age=30, pins={"attractiveness": 7})
    text = likeness.prompt(m)
    assert m["beauty"] in beauty_types.TYPES
    assert "Expression:" in text
