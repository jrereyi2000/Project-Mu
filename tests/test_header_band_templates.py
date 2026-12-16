"""header_band templates load from tools/madden_pilot/attribute_digits.json, not pipeline."""
import builtins
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

from tools.madden_pilot import header_band


ROOT = Path(__file__).resolve().parent.parent


def test_templates_path_is_beside_header_band_and_matches_schema():
    path = Path(header_band.TEMPLATES_PATH)
    assert path.resolve() == Path(header_band.__file__).resolve().parent / "attribute_digits.json"
    assert path.is_file()
    doc = json.loads(path.read_text())
    height, width = doc["size"]
    assert set(doc["digits"]) == set("0123456789")
    assert all(len(values) == height * width for values in doc["digits"].values())


def test_templates_loads_local_json_without_pipeline_attribute_reader(monkeypatch):
    real_import = builtins.__import__

    def no_pipeline_attribute_reader(name, *args, **kwargs):
        if name == "pipeline.attribute_reader" or name.startswith("pipeline.attribute_reader."):
            raise AssertionError("header_band must not import pipeline.attribute_reader")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_pipeline_attribute_reader)
    monkeypatch.setattr(header_band, "_TEMPLATES", None)
    found = header_band.templates()
    assert found is not None
    entries, shape = found
    doc = json.loads(Path(header_band.TEMPLATES_PATH).read_text())
    assert shape == tuple(doc["size"])
    assert set(entries) == set("0123456789")
    for digit, template in entries.items():
        assert isinstance(template, np.ndarray)
        assert template.shape == shape
        np.testing.assert_allclose(template, np.array(doc["digits"][digit], float).reshape(shape))


def test_load_templates_reads_an_explicit_path(tmp_path):
    path = tmp_path / "digits.json"
    path.write_text(json.dumps({"size": [2, 2], "digits": {str(d): [0, 1, 2, 3] for d in range(10)}}))
    entries, shape = header_band.load_templates(path)
    assert shape == (2, 2)
    assert set(entries) == set("0123456789")
    assert all(entry.shape == (2, 2) for entry in entries.values())


def test_fresh_interpreter_loads_templates_without_importing_pipeline_attribute_reader():
    script = (
        "import sys\n"
        "from tools.madden_pilot import header_band\n"
        "assert 'pipeline.attribute_reader' not in sys.modules\n"
        "found = header_band.templates()\n"
        "assert found is not None and len(found[0]) == 10\n"
        "assert 'pipeline.attribute_reader' not in sys.modules\n"
    )
    result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
