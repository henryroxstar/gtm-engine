"""Guards for the prose-loss check — the other half of the §R10 gate.

The line ratchet made growth a recorded decision; it also created a cheaper way to pay for
growth: delete the explanation (the incident is recorded once, in ``docs/RULES.md`` §R10).
These pin what makes the check worth having: it measures WORDS of comments AND docstrings —
the losses that motivated it were docstrings a ``#`` grep could not see — it fires only on the
payment shape (code up, prose down), a reflow is not a loss, and a sanction must be a dated
entry ADDED in the same change.
"""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("prose_check", ROOT / "tests/lint/prose_check.py")
assert _spec and _spec.loader
pc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pc)


@pytest.fixture(autouse=True)
def _isolate_git_env(monkeypatch):
    """Subprocess git calls in tests must not inherit GIT_* vars from pre-commit or pre-push hooks."""
    for var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX"):
        monkeypatch.delenv(var, raising=False)


LONG_DOC = '"""' + " ".join(f"word{i}" for i in range(30)) + '"""\n'
SHORT_DOC = '"""word0 word1 word2 word3 word4"""\n'
CODE3 = "a = 1\nb = 2\nc = 3\n"
CODE5 = CODE3 + "d = 4\ne = 5\n"


# --- the measurement ---------------------------------------------------------------------- #


def test_docstrings_count_as_prose_not_only_hash_comments():
    """The grep that missed 323 words: a module with no ``#`` at all still carries prose."""
    assert pc.prose_words(LONG_DOC + CODE3) == 30
    assert pc.prose_words("# one two three\n" + CODE3) == 3
    assert pc.prose_words("#: attribute doc here\nX = 1\n") == 3


def test_a_docstring_is_not_a_code_line():
    assert pc.code_lines(LONG_DOC + CODE3) == 3
    assert pc.code_lines("def f():\n" + '    """two\n    lines\n    """\n' + "    return 1\n") == 2
    assert pc.code_lines("# only a comment\n\n") == 0


# --- the shape it fires on ---------------------------------------------------------------- #


def test_code_growth_paid_with_prose_is_a_finding():
    hit = pc.paid_with_prose(LONG_DOC + CODE3, SHORT_DOC + CODE5)
    assert hit == (2, -25), "code +2 lines, prose -25 words"


def test_a_reflow_of_the_same_words_is_not_a_loss():
    wrapped = '"""' + "\n".join(f"word{i}" for i in range(30)) + '\n"""\n'
    assert pc.paid_with_prose(LONG_DOC + CODE3, wrapped + CODE5) is None


def test_prose_growing_with_code_is_fine():
    assert pc.paid_with_prose(SHORT_DOC + CODE3, LONG_DOC + CODE5) is None


def test_prose_shrinking_while_code_shrinks_is_a_deletion_not_a_payment():
    """Removing a function with its docstring is an ordinary edit; nothing was paid for."""
    base = "def f():\n" + '    """explains f at length and depth"""\n' + "    return 1\n" + CODE3
    assert pc.paid_with_prose(base, CODE3) is None


def test_a_compressed_docstring_with_moved_code_is_still_a_finding():
    """The B19 shape: refactor code into a helper (net +lines) and trim the docstring to fit."""
    base = "def f(x):\n" + '    """' + " ".join(["why"] * 40) + '"""\n' + "    return x\n"
    new = (
        "def _g(x):\n    return x\n\n\ndef f(x):\n"
        + '    """why why why."""\n'
        + "    return _g(x)\n"
    )
    hit = pc.paid_with_prose(base, new)
    assert hit is not None and hit[0] > 0 and hit[1] < 0


# --- the sanction ------------------------------------------------------------------------- #


def test_a_dated_entry_added_in_this_change_sanctions_the_shrink():
    new = "backend/x.py  # 2026-11-14 the deleted paragraph described a flag removed in #700\n"
    assert pc.sanction("backend/x.py", base_allowlist="", new_allowlist=new) is None


def test_an_entry_already_on_the_base_is_inert_history_not_a_standing_exemption():
    """The list is append-only and greppable; a past sanction never covers a new shrink."""
    old = "backend/x.py  # 2026-11-01 earlier, unrelated shrink\n"
    why = pc.sanction("backend/x.py", base_allowlist=old, new_allowlist=old)
    assert why is not None and "add a dated entry" in why


def test_an_undated_entry_does_not_sanction():
    new = "backend/x.py  # trimmed\n"
    why = pc.sanction("backend/x.py", base_allowlist="", new_allowlist=new)
    assert why is not None and "dated" in why


def test_the_finding_carries_the_fix():
    findings = pc.check(
        {"backend/x.py": (LONG_DOC + CODE3, SHORT_DOC + CODE5)},
        base_allowlist="",
        new_allowlist="",
    )
    assert len(findings) == 1
    where, what, fix = findings[0]
    assert where == "backend/x.py"
    assert "+2" in what and "-25" in what
    assert "restore" in fix and pc.ALLOWLIST_REL in fix


# --- end to end against git --------------------------------------------------------------- #


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
    ).stdout


def test_against_a_real_base_ref(tmp_path: Path, monkeypatch):
    repo = tmp_path
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    (repo / "backend").mkdir()
    (repo / "tests/lint").mkdir(parents=True)
    (repo / "backend/x.py").write_text(LONG_DOC + CODE3)
    (repo / pc.ALLOWLIST_REL).write_text("")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    (repo / "backend/x.py").write_text(SHORT_DOC + CODE5)
    monkeypatch.setattr(pc, "ROOT", repo)
    monkeypatch.setattr(pc, "ALLOWLIST", repo / pc.ALLOWLIST_REL)

    assert pc.main(["--base", "HEAD", "backend/x.py"]) == 1

    (repo / pc.ALLOWLIST_REL).write_text("backend/x.py  # 2026-11-14 sanctioned in the test\n")
    assert pc.main(["--base", "HEAD", "backend/x.py"]) == 0


def test_no_base_is_a_declared_noop(capsys):
    assert pc.main([]) == 0
    assert "no --base" in capsys.readouterr().out
