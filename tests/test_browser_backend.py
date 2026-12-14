"""Tests for the BrowserBackend (DRAFT_CLASS_IMPORT_AND_PORTRAITS §2.7, U5).

Every test uses a tiny Python script written into ``tmp_path`` as the external
command: it writes a 1x1 PNG, or nothing, or fails. No browser, network call or
image model is involved.
"""

from __future__ import annotations

import base64
import io
import json
import sys
import textwrap

from pathlib import Path

import pytest
from PIL import Image

from headshots.local.backends import BrowserBackend, get_backend


def _one_pixel_png() -> bytes:
    """Return a real 1x1 PNG."""
    buf = io.BytesIO()
    Image.new("RGB", (1, 1), (12, 34, 56)).save(buf, format="PNG")
    return buf.getvalue()


PNG_BYTES = _one_pixel_png()
PNG_B64 = base64.b64encode(PNG_BYTES).decode("ascii")


def _script(tmp_path, body: str, name: str = "fake_agent.py"):
    """Write a stand-in for the browser automation script."""
    path = tmp_path / name
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return path


def _command(script, *extra):
    return [sys.executable, str(script), *extra]


def _out_dir(tmp_path, name: str = "out"):
    path = tmp_path / name
    path.mkdir()
    return path


def test_get_backend_returns_browser_backend(tmp_path):
    backend = get_backend(
        "browser",
        {"command": [sys.executable, "-c", "pass"], "out_dir": str(tmp_path)},
    )
    assert isinstance(backend, BrowserBackend)


def test_get_backend_is_case_insensitive(tmp_path):
    backend = get_backend(
        "BROWSER",
        {"command": [sys.executable, "-c", "pass"], "out_dir": str(tmp_path)},
    )
    assert isinstance(backend, BrowserBackend)


def test_generate_returns_the_written_png_bytes(tmp_path):
    out = _out_dir(tmp_path)
    script = _script(
        tmp_path,
        f"""
        import base64, pathlib
        out = pathlib.Path({str(out)!r})
        (out / "shot.png").write_bytes(base64.b64decode({PNG_B64!r}))
        """,
    )

    backend = get_backend("browser", {"command": _command(script), "out_dir": str(out)})
    data = backend.generate("a portrait prompt")

    assert data == PNG_BYTES


def test_generate_ignores_stale_files_and_returns_the_new_one(tmp_path):
    out = _out_dir(tmp_path)
    (out / "old.png").write_bytes(b"not the answer")
    script = _script(
        tmp_path,
        f"""
        import base64, pathlib
        out = pathlib.Path({str(out)!r})
        (out / "fresh.png").write_bytes(base64.b64decode({PNG_B64!r}))
        """,
    )

    backend = BrowserBackend({"command": _command(script), "out_dir": str(out)})

    assert backend.generate("prompt") == PNG_BYTES


def test_prompt_is_passed_after_the_flag_and_never_through_a_shell(tmp_path):
    out = _out_dir(tmp_path)
    argv_path = tmp_path / "argv.json"
    script = _script(
        tmp_path,
        f"""
        import json, sys
        argv_path = {str(argv_path)!r}
        open(argv_path, "w", encoding="utf-8").write(json.dumps(sys.argv[1:]))
        """,
    )
    prompt = 's quarterback; touch "{0}/pwned".txt'.format(tmp_path)

    backend = BrowserBackend({"command": _command(script), "out_dir": str(out)})
    with pytest.raises(RuntimeError, match="wrote no new image"):
        backend.generate(prompt, config={"timeout": 2})

    assert json.loads(argv_path.read_text(encoding="utf-8")) == ["--prompt", prompt]
    assert not (tmp_path / "pwned.txt").exists()


def test_prompt_flag_is_configurable_and_a_falsy_flag_adds_nothing(tmp_path):
    out = _out_dir(tmp_path)
    argv_path = tmp_path / "argv.json"
    script = _script(
        tmp_path,
        f"""
        import json, sys
        open({str(argv_path)!r}, "w", encoding="utf-8").write(json.dumps(sys.argv[1:]))
        """,
    )

    backend = BrowserBackend(
        {"command": _command(script), "out_dir": str(out), "prompt_flag": "--text"}
    )
    with pytest.raises(RuntimeError):
        backend.generate("hello", config={"timeout": 2})
    assert json.loads(argv_path.read_text(encoding="utf-8")) == ["--text", "hello"]

    backend_no_flag = BrowserBackend(
        {"command": _command(script), "out_dir": str(out), "prompt_flag": ""}
    )
    with pytest.raises(RuntimeError):
        backend_no_flag.generate("hello", config={"timeout": 2})
    assert json.loads(argv_path.read_text(encoding="utf-8")) == ["hello"]


def test_a_string_command_is_split_with_shlex(tmp_path):
    out = _out_dir(tmp_path)
    script = _script(
        tmp_path,
        f"""
        import base64, pathlib
        out = pathlib.Path({str(out)!r})
        (out / "shot.png").write_bytes(base64.b64decode({PNG_B64!r}))
        """,
    )

    command = f"{sys.executable} {script}"
    backend = BrowserBackend({"command": command, "out_dir": str(out)})

    assert backend.generate("prompt") == PNG_BYTES


def test_a_timeout_raises_runtime_error_naming_the_command_and_timeout(tmp_path):
    out = _out_dir(tmp_path)
    script = _script(
        tmp_path,
        """
        import time
        time.sleep(10)
        """,
    )

    backend = BrowserBackend(
        {"command": _command(script), "out_dir": str(out), "timeout": 0.5}
    )
    with pytest.raises(RuntimeError) as ctx:
        backend.generate("prompt")

    message = str(ctx.value)
    assert "timed out" in message
    assert "0.5s" in message
    assert str(script) in message


def test_a_command_that_writes_nothing_raises_runtime_error(tmp_path):
    out = _out_dir(tmp_path)
    script = _script(tmp_path, "pass\n")

    backend = BrowserBackend({"command": _command(script), "out_dir": str(out)})
    with pytest.raises(RuntimeError) as ctx:
        backend.generate("prompt", config={"timeout": 0.6, "poll": 0.1})

    message = str(ctx.value)
    assert "wrote no new image" in message
    assert str(out) in message
    assert "0.6s" in message


def test_a_non_zero_exit_raises_with_the_last_stderr_lines(tmp_path):
    out = _out_dir(tmp_path)
    script = _script(
        tmp_path,
        """
        import sys
        print("first line", file=sys.stderr)
        print("the browser crashed", file=sys.stderr)
        sys.exit(3)
        """,
    )

    backend = BrowserBackend({"command": _command(script), "out_dir": str(out)})
    with pytest.raises(RuntimeError) as ctx:
        backend.generate("prompt")

    message = str(ctx.value)
    assert "exited with status 3" in message
    assert "the browser crashed" in message


def test_a_non_zero_exit_raises_even_when_it_wrote_a_file(tmp_path):
    out = _out_dir(tmp_path)
    script = _script(
        tmp_path,
        f"""
        import base64, pathlib, sys
        out = pathlib.Path({str(out)!r})
        (out / "shot.png").write_bytes(base64.b64decode({PNG_B64!r}))
        sys.exit(1)
        """,
    )

    backend = BrowserBackend({"command": _command(script), "out_dir": str(out)})
    with pytest.raises(RuntimeError, match="exited with status 1"):
        backend.generate("prompt")


def test_a_missing_executable_raises_runtime_error(tmp_path):
    backend = BrowserBackend(
        {"command": [str(tmp_path / "no-such-agent")], "out_dir": str(tmp_path)}
    )
    with pytest.raises(RuntimeError, match="could not run command"):
        backend.generate("prompt")


def test_seed_is_accepted_and_ignored(tmp_path):
    out = _out_dir(tmp_path)
    script = _script(
        tmp_path,
        f"""
        import base64, pathlib, uuid
        out = pathlib.Path({str(out)!r})
        (out / f"shot-{{uuid.uuid4().hex}}.png").write_bytes(
            base64.b64decode({PNG_B64!r}))
        """,
    )
    backend = BrowserBackend({"command": _command(script), "out_dir": str(out)})
    quick = {"timeout": 10, "poll": 0.05}

    first = backend.generate("prompt", seed=1, config=quick)
    second = backend.generate("prompt", seed=987654321, config=quick)
    third = backend.generate("prompt", seed=None, config=quick)

    assert first == second == third == PNG_BYTES


def test_a_command_that_overwrites_the_same_filename_counts_as_the_output(tmp_path):
    out = _out_dir(tmp_path)
    (out / "shot.png").write_bytes(PNG_BYTES)
    bigger = io.BytesIO()
    Image.new("RGB", (2, 1), (200, 10, 10)).save(bigger, format="PNG")
    bigger_b64 = base64.b64encode(bigger.getvalue()).decode("ascii")
    script = _script(
        tmp_path,
        f"""
        import base64, pathlib
        out = pathlib.Path({str(out)!r})
        (out / "shot.png").write_bytes(base64.b64decode({bigger_b64!r}))
        """,
    )
    backend = BrowserBackend({"command": _command(script), "out_dir": str(out)})

    data = backend.generate("prompt", config={"timeout": 10, "poll": 0.05})

    assert data == bigger.getvalue()
    assert (out / "shot.png").read_bytes() == bigger.getvalue()


def test_the_reference_image_is_written_to_ref_path(tmp_path):
    out = _out_dir(tmp_path)
    ref_path = tmp_path / "refs" / "face.png"
    seen = tmp_path / "seen.json"
    script = _script(
        tmp_path,
        f"""
        import base64, json, os, pathlib
        path = pathlib.Path(os.environ["MU_BROWSER_REF_PATH"])
        json.dump({{"env_path": str(path), "content": base64.b64encode(
            path.read_bytes()).decode("ascii")}}, open({str(seen)!r}, "w"))
        out = pathlib.Path({str(out)!r})
        (out / "shot.png").write_bytes(base64.b64decode({PNG_B64!r}))
        """,
    )

    backend = BrowserBackend(
        {"command": _command(script), "out_dir": str(out), "ref_path": str(ref_path)}
    )
    backend.generate("prompt", ref_image=PNG_BYTES)

    payload = json.loads(seen.read_text(encoding="utf-8"))
    assert payload["env_path"] == str(ref_path)
    assert base64.b64decode(payload["content"]) == PNG_BYTES
    assert ref_path.read_bytes() == PNG_BYTES


def test_the_reference_image_uses_a_temp_file_without_ref_path(tmp_path):
    out = _out_dir(tmp_path)
    seen = tmp_path / "seen.json"
    script = _script(
        tmp_path,
        f"""
        import json, os
        json.dump({{"path": os.environ["MU_BROWSER_REF_PATH"]}},
                  open({str(seen)!r}, "w"))
        """,
    )

    backend = BrowserBackend({"command": _command(script), "out_dir": str(out)})
    with pytest.raises(RuntimeError):
        backend.generate("prompt", ref_image=PNG_BYTES, config={"timeout": 2})

    temp_path = json.loads(seen.read_text(encoding="utf-8"))["path"]
    assert temp_path.endswith(".png")
    # The temp reference file is removed once the call is over.
    assert not Path(temp_path).exists()


def test_profile_is_exported_to_the_command(tmp_path):
    out = _out_dir(tmp_path)
    seen = tmp_path / "seen.json"
    script = _script(
        tmp_path,
        f"""
        import json, os
        json.dump({{"profile": os.environ.get("MU_BROWSER_PROFILE")}},
                  open({str(seen)!r}, "w"))
        """,
    )

    backend = BrowserBackend(
        {"command": _command(script), "out_dir": str(out), "profile": "mu-free-route"}
    )
    with pytest.raises(RuntimeError):
        backend.generate("prompt", config={"timeout": 2})

    assert json.loads(seen.read_text(encoding="utf-8"))["profile"] == "mu-free-route"


def test_missing_command_and_out_dir_raise_value_error(tmp_path):
    with pytest.raises(ValueError, match="'command'"):
        BrowserBackend({"out_dir": str(tmp_path)}).generate("prompt")
    with pytest.raises(ValueError, match="'out_dir'"):
        BrowserBackend({"command": [sys.executable, "-c", "pass"]}).generate("prompt")


def test_out_dir_is_created_when_missing(tmp_path):
    out = tmp_path / "nested" / "out"
    script = _script(
        tmp_path,
        f"""
        import base64, pathlib
        out = pathlib.Path({str(out)!r})
        (out / "shot.png").write_bytes(base64.b64decode({PNG_B64!r}))
        """,
    )

    backend = BrowserBackend({"command": _command(script), "out_dir": str(out)})

    assert backend.generate("prompt") == PNG_BYTES
    assert out.is_dir()
