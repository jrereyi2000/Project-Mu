"""The conftest guard covers the tuning loop's own process probe (audit-cp LOW-1, M-2511).

`supersim_loop.clear_applied_tree` asks `process_check.process_running_state` directly, not the
`is_madden_running`/`madden_running_state` pair the conftest guard wrapped first. A test that reaches the clear
without pinning the answer must fail loudly *before* anything is deleted, not receive the live PC's answer and
delete the real `Mu Tune`. This file deliberately pins nothing.
"""
import json

import pytest

from engines.tuning import supersim_loop as S


def _applied_tree(tmp_path):
    moddata = tmp_path / "ModData"
    folder = moddata / "Mu Tune" / "Data"
    folder.mkdir(parents=True)
    (folder / "mods.json").write_text(json.dumps([{"name": "Mu Tune unit", "version": "iter0-deadbeef",
                                                   "file_name": "Mu_MuTune.fbmod"}]))
    (tmp_path / "datapath.old").write_text(r"Program Files\EA Games\Madden NFL 27\ModData\Mu Tune")
    return moddata, folder


def test_an_unpinned_clear_never_reaches_the_live_process_probe(tmp_path):
    moddata, folder = _applied_tree(tmp_path)
    with pytest.raises(AssertionError) as exc:
        S.clear_applied_tree(S.PACK, moddata=str(moddata))
    assert "running" in str(exc.value) and "mock_process_running" in str(exc.value)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ModData", "datapath.old"]
    assert (folder / "mods.json").exists() and (tmp_path / "datapath.old").exists()


def test_the_guard_is_the_conftests_own(tmp_path):
    """The refusal names the sanctioned pins, so a reader of the failure knows the two ways out."""
    moddata, _ = _applied_tree(tmp_path)
    with pytest.raises(AssertionError) as exc:
        S._process_state(list(S.BLOCKING_PROCESSES))
    assert "Inject `running=`" in str(exc.value) or "mock_process_running" in str(exc.value)
    assert moddata.exists()
