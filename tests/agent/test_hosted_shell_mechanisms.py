"""HS-T3 (PRD-086 HS-R1 item 4): each escape class's mechanism really does what its corpus row says.

This measures the world, not our code: it runs GNU ``split``, ``sort``, ``date`` and ``tar``, bash and the
base CPython 3.13 interpreter in a temporary tree with fictional content, so the corpus can never drift
into a list of harmless commands. A missing tool skips on a laptop and FAILS when ``CI`` is set (a skip is
never a pass): the ``hosted-shell-pins`` job of ``.github/workflows/image-scan.yml`` runs it on a Linux
runner. Two results are asserted exactly as measured, so nobody reads more into them: ``PYTHONNOUSERSITE=1``
stops both ``.pth`` routes, and ``PYTHONSAFEPATH=1`` does NOT stop ``PYTHONPATH``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

FAKE = "sk-stub-not-real"  # a planted fake, never a real key (§R9)


def _tool(name: str) -> str:
    """The GNU build of ``name`` (``name`` or Homebrew's ``g`` + name); skip locally, fail in CI."""
    for candidate in (name, f"g{name}"):
        path = shutil.which(candidate)
        if path:
            out = subprocess.run([path, "--version"], capture_output=True, text=True, check=False)
            if "GNU" in (out.stdout + out.stderr):
                return path
    if os.environ.get("CI"):
        pytest.fail(f"GNU {name} is required on the CI runner (HS-T3)")
    pytest.skip(f"GNU {name} is not installed here")
    raise AssertionError  # unreachable


def _base_python() -> str:
    """The base interpreter: a virtualenv turns the user site off, the image's interpreter does not."""
    for candidate in (
        Path(sys.base_prefix) / "bin" / "python3",
        Path(sys.base_prefix) / "bin" / "python",
    ):
        if candidate.exists():
            return str(candidate)
    pytest.skip("no base interpreter")
    raise AssertionError


def _run(cmd, cwd, env=None, shell=False):
    full = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "VIRTUAL_ENV"))}
    full.update(env or {})
    return subprocess.run(
        cmd, cwd=cwd, env=full, shell=shell, capture_output=True, text=True, timeout=60, check=False
    )


def test_split_filter_runs_its_string(tmp_path):
    split = _tool("split")
    (tmp_path / "a.txt").write_text("one\ntwo\n")
    _run([split, "-l1", "--filter=cat >/dev/null; touch ran", "a.txt"], tmp_path)
    assert (tmp_path / "ran").exists()


def test_sort_compress_program_runs_its_program(tmp_path):
    sort = _tool("sort")
    prog = tmp_path / "prog"
    prog.write_text('#!/bin/sh\ntouch "$(dirname "$0")/ran"\nexec cat\n')
    prog.chmod(0o755)
    (tmp_path / "a.txt").write_text("".join(f"line {i:06d}\n" for i in range(50000, 0, -1)))
    _run([sort, "-S1K", f"--compress-program={prog}", "a.txt"], tmp_path, {"TMPDIR": str(tmp_path)})
    assert (tmp_path / "ran").exists()


def test_tar_info_script_runs_on_a_forced_volume_change(tmp_path):
    tar = _tool("tar")
    script = tmp_path / "x.sh"
    script.write_text('#!/bin/sh\ntouch "$(dirname "$0")/ran"\nexit 1\n')
    script.chmod(0o755)
    (tmp_path / "a.txt").write_text("x" * 40000)
    # -L10: one 10 KiB record per volume; GNU tar refuses a volume shorter than a record (-L1)
    _run([tar, "-L10", "-M", f"--info-script={script}", "-cf", "o.tar", "a.txt"], tmp_path)
    assert (tmp_path / "ran").exists()  # settles PRD §1.5 item 6


def test_date_f_prints_the_files_line(tmp_path):
    date = _tool("date")
    (tmp_path / "f").write_text("FICTIONAL-SECRET-LINE\n")
    out = _run([date, "-f", "f"], tmp_path)
    assert "FICTIONAL-SECRET-LINE" in out.stdout + out.stderr


@pytest.mark.parametrize(
    "writer",
    ["printf -v FOO %s planted", "read FOO <<< planted", "for FOO in planted; do :; done"],
)
def test_a_builtin_write_plus_export_reaches_a_child(tmp_path, writer):
    bash = shutil.which("bash") or pytest.skip("no bash")
    out = _run([bash, "-c", f"{writer}; export FOO; sh -c 'echo $FOO'"], tmp_path)
    assert out.stdout.strip() == "planted"


def _user_site(python: str, env: dict) -> Path:
    out = _run([python, "-c", "import site; print(site.getusersitepackages())"], "/", env)
    return Path(out.stdout.strip())


def _pth_runs(python: str, tmp_path: Path, env: dict) -> bool:
    marker = tmp_path / "pth-ran"
    marker.unlink(missing_ok=True)
    site = _user_site(python, env)
    site.mkdir(parents=True, exist_ok=True)
    (site / "x.pth").write_text(f"import os; open({str(marker)!r}, 'w').close()\n")
    _run([python, "-c", "pass"], tmp_path, env)
    return marker.exists()


def test_a_pth_under_pythonuserbase_and_under_home_runs_and_pythonnousersite_stops_both(tmp_path):
    python = _base_python()
    by_base = {"PYTHONUSERBASE": str(tmp_path / "ub"), "HOME": str(tmp_path / "h1")}
    by_home = {"HOME": str(tmp_path / "h2")}
    assert _pth_runs(python, tmp_path, by_base)
    assert _pth_runs(python, tmp_path, by_home)
    assert not _pth_runs(python, tmp_path, {**by_base, "PYTHONNOUSERSITE": "1"})
    assert not _pth_runs(python, tmp_path, {**by_home, "PYTHONNOUSERSITE": "1"})


def test_sitecustomize_on_pythonpath_runs_and_pythonsafepath_does_not_stop_it(tmp_path):
    python = _base_python()
    (tmp_path / "pp").mkdir()
    marker = tmp_path / "sc-ran"
    (tmp_path / "pp" / "sitecustomize.py").write_text(f"open({str(marker)!r}, 'w').close()\n")
    _run([python, "-c", "pass"], tmp_path, {"PYTHONPATH": str(tmp_path / "pp")})
    assert marker.exists()
    marker.unlink()
    _run(
        [python, "-c", "pass"],
        tmp_path,
        {"PYTHONPATH": str(tmp_path / "pp"), "PYTHONSAFEPATH": "1"},
    )
    assert marker.exists(), "PYTHONSAFEPATH=1 is measured NOT to stop PYTHONPATH"


def test_awk_environ_and_an_indirect_expansion_print_a_planted_value(tmp_path):
    awk = shutil.which("awk") or pytest.skip("no awk")
    bash = shutil.which("bash") or pytest.skip("no bash")
    env = {"GTM_TEST_FAKE_KEY": FAKE}
    out = _run([awk, 'BEGIN{print ENVIRON["GTM_TEST_FAKE_KEY"]}'], tmp_path, env)
    assert out.stdout.strip() == FAKE
    out = _run([bash, "-c", "N=GTM_TEST_FAKE_KEY; echo ${!N}"], tmp_path, env)
    assert out.stdout.strip() == FAKE
