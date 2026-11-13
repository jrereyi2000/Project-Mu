"""tools/p8_scratch_franchise.sh: the guard paths only (M-0952 item 3).

Offline and side-effect free: every case runs `help` (or a guard that refuses before any command), and
a stub `docker` records whether anything got as far as the database. No database is read, written,
dropped or created, and no server is started.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "tools" / "p8_scratch_franchise.sh"

DOCKER_STUB = """#!/usr/bin/env bash
printf 'docker %s\\n' "$*" >> "$DOCKER_MARKER"
exit 99
"""


def _run(tmp_path: Path, *args: str, **overrides: str):
    """Run the script with a stub docker; return (result, marker path)."""
    directory = tmp_path / "bin"
    directory.mkdir(exist_ok=True)
    docker = directory / "docker"
    docker.write_text(DOCKER_STUB, encoding="utf-8")
    docker.chmod(0o755)
    marker = tmp_path / "docker-called"
    env = {
        "PATH": f"{directory}:/usr/local/bin:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "LANG": "C.UTF-8",
        "DOCKER_MARKER": str(marker),
        "MU_SCRATCH_DIR": str(tmp_path / "scratch"),
    }
    env.update(overrides)
    result = subprocess.run(
        [str(SCRIPT), *args], cwd=str(REPO_ROOT), env=env,
        capture_output=True, text=True, check=False,
    )
    return result, marker


def test_a_zero_padded_live_port_is_refused_like_eight_thousand(tmp_path: Path) -> None:
    """The guard compares strings, so 08000 used to slip past it (M-0952 item 3a)."""
    result, marker = _run(tmp_path, "status", MU_SCRATCH_PORT="08000")

    assert result.returncode == 2
    assert "refusing port 8000" in result.stderr
    assert not marker.exists()               # nothing reached docker


def test_the_plain_live_port_is_still_refused(tmp_path: Path) -> None:
    result, marker = _run(tmp_path, "status", MU_SCRATCH_PORT="8000")

    assert result.returncode == 2
    assert "refusing port 8000" in result.stderr
    assert not marker.exists()


def test_a_scratch_port_is_accepted(tmp_path: Path) -> None:
    result, _ = _run(tmp_path, "help", MU_SCRATCH_PORT="08011")

    assert result.returncode == 0
    assert "usage: p8_scratch_franchise.sh" not in result.stdout   # usage comes from the header
    assert "up" in result.stdout and "drop" in result.stdout


def test_a_mu_scratch_db_override_is_accepted(tmp_path: Path) -> None:
    """A self-test needs its own copy, so MU_SCRATCH_DB names it (M-0952 item 3b)."""
    result, marker = _run(tmp_path, "help", MU_SCRATCH_DB="mu_scratch_builder_12_selftest")

    assert result.returncode == 0
    assert not marker.exists()


def test_a_real_database_override_is_refused(tmp_path: Path) -> None:
    for name in ("madden_mu2026", "postgres"):
        result, marker = _run(tmp_path, "help", MU_SCRATCH_DB=name)

        assert result.returncode == 2, name
        assert "must be mu_scratch_*" in result.stderr
        assert not marker.exists()
