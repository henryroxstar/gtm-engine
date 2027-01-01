"""Guards for the type gate — the two-leg judge over a pyright report (PRD-080 BL-R10, T10 (c)).

The gate exists to catch one failure: a new unresolved import or undefined name passing CI.
These pins hold the two properties that make it usable: the hard leg fails on exactly those
two rules with the hit printed, and the baseline leg fails only on a NEW error — an existing
error that merely moved to another line must not fail, or every edit to a file with history
pays for the file's history.

The script is fed a synthetic report through ``--pyright-json`` so none of this runs pyright.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("type_gate", ROOT / "tests/lint/type_gate.py")
assert _spec and _spec.loader
type_gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(type_gate)


def _diag(file: str, line: int, rule: str, message: str, severity: str = "error") -> dict:
    """One pyright ``generalDiagnostics`` entry, in the shape ``--outputjson`` emits."""
    return {
        "file": file,
        "severity": severity,
        "message": message,
        "range": {
            "start": {"line": line - 1, "character": 0},
            "end": {"line": line - 1, "character": 1},
        },
        "rule": rule,
    }


def _report(tmp_path: Path, diags: list[dict]) -> Path:
    errors = sum(1 for d in diags if d["severity"] == "error")
    path = tmp_path / "pyright.json"
    path.write_text(
        json.dumps(
            {
                "version": "1.1.0",
                "generalDiagnostics": diags,
                "summary": {
                    "filesAnalyzed": 3,
                    "errorCount": errors,
                    "warningCount": len(diags) - errors,
                    "informationCount": 0,
                    "timeInSec": 0.1,
                },
            }
        ),
        encoding="utf-8",
    )
    return path


def _baseline(tmp_path: Path, entries: dict[str, int]) -> Path:
    path = tmp_path / "type_baseline.json"
    path.write_text(json.dumps({"entries": entries}), encoding="utf-8")
    return path


def _run(report: Path, baseline: Path, *extra: str) -> int:
    return type_gate.main(["--pyright-json", str(report), "--baseline", str(baseline), *extra])


# Two pre-existing errors in a fictional package, as the baseline would record them.
EXISTING = [
    _diag("pkg/alpha.py", 10, "reportArgumentType", 'Argument of type "str" cannot be assigned'),
    _diag(
        "pkg/beta.py", 4, "reportOptionalMemberAccess", '"get" is not a known attribute of "None"'
    ),
]
EXISTING_BASELINE = {
    'pkg/alpha.py | reportArgumentType | Argument of type "str" cannot be assigned': 1,
    'pkg/beta.py | reportOptionalMemberAccess | "get" is not a known attribute of "None"': 1,
}


# --- the hard leg: unresolved imports and undefined names never pass -------------------- #


def test_unresolved_import_fails_and_is_printed(tmp_path, capsys):
    report = _report(
        tmp_path,
        EXISTING
        + [
            _diag(
                "pkg/gamma.py", 7, "reportMissingImports", 'Import "nowhere" could not be resolved'
            )
        ],
    )
    assert _run(report, _baseline(tmp_path, EXISTING_BASELINE)) == 1
    out = capsys.readouterr().out
    assert 'pkg/gamma.py:7 reportMissingImports Import "nowhere" could not be resolved' in out


def test_undefined_name_fails_even_when_the_baseline_lists_it(tmp_path, capsys):
    """The hard leg is never baselined: a listed undefined name still fails."""
    hit = _diag("pkg/delta.py", 2, "reportUndefinedVariable", '"missing_name" is not defined')
    baseline = dict(EXISTING_BASELINE)
    baseline['pkg/delta.py | reportUndefinedVariable | "missing_name" is not defined'] = 1
    assert _run(_report(tmp_path, EXISTING + [hit]), _baseline(tmp_path, baseline)) == 1
    assert (
        'pkg/delta.py:2 reportUndefinedVariable "missing_name" is not defined'
        in capsys.readouterr().out
    )


# --- the baseline leg: only a NEW error fails --------------------------------------------- #


def test_new_error_outside_the_baseline_fails(tmp_path, capsys):
    new = _diag("pkg/alpha.py", 30, "reportCallIssue", "Expected 1 positional argument")
    assert _run(_report(tmp_path, EXISTING + [new]), _baseline(tmp_path, EXISTING_BASELINE)) == 1
    out = capsys.readouterr().out
    assert "pkg/alpha.py:30 reportCallIssue Expected 1 positional argument" in out
    assert "--write-baseline" in out  # tells the reader how to look at / accept it


def test_second_occurrence_of_a_listed_error_is_new(tmp_path, capsys):
    """The baseline is a multiset: the same message a second time in the same file is new."""
    dup = _diag(
        "pkg/alpha.py", 50, "reportArgumentType", 'Argument of type "str" cannot be assigned'
    )
    assert _run(_report(tmp_path, EXISTING + [dup]), _baseline(tmp_path, EXISTING_BASELINE)) == 1
    assert "baseline allows 1" in capsys.readouterr().out


def test_same_errors_on_other_lines_pass(tmp_path, capsys):
    moved = [
        _diag(
            "pkg/alpha.py", 99, "reportArgumentType", 'Argument  of type "str"\ncannot be assigned'
        ),
        _diag(
            "pkg/beta.py",
            1,
            "reportOptionalMemberAccess",
            '"get" is not a known attribute of "None"',
        ),
    ]
    assert _run(_report(tmp_path, moved), _baseline(tmp_path, EXISTING_BASELINE)) == 0
    assert "0 new" in capsys.readouterr().out


def test_fewer_errors_pass_with_the_shrink_hint(tmp_path, capsys):
    assert _run(_report(tmp_path, EXISTING[:1]), _baseline(tmp_path, EXISTING_BASELINE)) == 0
    assert "baseline can shrink by 1: run --write-baseline" in capsys.readouterr().out


def test_warnings_count_for_neither_leg(tmp_path):
    warnings = [
        _diag("pkg/alpha.py", 2, "reportUnusedImport", '"os" is not accessed', "warning"),
    ]
    assert _run(_report(tmp_path, EXISTING + warnings), _baseline(tmp_path, EXISTING_BASELINE)) == 0


def test_hard_rule_is_a_hit_at_any_severity(tmp_path, capsys):
    """A one-line pyproject change (`reportMissingImports = "warning"`, or `typeCheckingMode = "off"`)
    must not silence the hard leg: the two hard rules are judged by rule name, never by severity."""
    soft = [
        _diag(
            "pkg/alpha.py",
            1,
            "reportMissingImports",
            'Import "soft" could not be resolved',
            "warning",
        ),
    ]
    assert _run(_report(tmp_path, EXISTING + soft), _baseline(tmp_path, EXISTING_BASELINE)) == 1
    assert 'pkg/alpha.py:1 reportMissingImports Import "soft" could not be resolved' in (
        capsys.readouterr().out
    )


def test_missing_baseline_fails_closed(tmp_path, capsys):
    assert _run(_report(tmp_path, EXISTING), tmp_path / "absent.json") == 1
    assert "--write-baseline" in capsys.readouterr().out


# --- regenerating the baseline ------------------------------------------------------------ #


def test_write_baseline_writes_sorted_stable_json(tmp_path):
    baseline = tmp_path / "type_baseline.json"
    diags = [
        _diag("pkg/zeta.py", 3, "reportReturnType", "Type is not assignable"),
        _diag(
            "pkg/alpha.py", 8, "reportArgumentType", 'Argument  of type "str"  cannot be assigned'
        ),
        _diag("pkg/alpha.py", 9, "reportArgumentType", 'Argument of type "str" cannot be assigned'),
        _diag("pkg/alpha.py", 1, "reportUnusedImport", '"x" is not accessed', "warning"),
    ]
    assert _run(_report(tmp_path, diags), baseline, "--write-baseline") == 0
    first = baseline.read_text(encoding="utf-8")
    assert _run(_report(tmp_path, list(reversed(diags))), baseline, "--write-baseline") == 0
    assert baseline.read_text(encoding="utf-8") == first  # order of input does not matter
    data = json.loads(first)
    keys = list(data["entries"])
    assert keys == sorted(keys)
    assert data["entries"] == {
        'pkg/alpha.py | reportArgumentType | Argument of type "str" cannot be assigned': 2,
        "pkg/zeta.py | reportReturnType | Type is not assignable": 1,
    }
    assert first.count("\n") >= len(keys)  # one key per line, so a diff shows exactly what moved
    assert _run(_report(tmp_path, diags), baseline) == 0  # what was written is what passes


def test_write_baseline_still_fails_on_a_hard_leg_hit(tmp_path):
    hit = _diag("pkg/gamma.py", 7, "reportMissingImports", 'Import "nowhere" could not be resolved')
    baseline = tmp_path / "type_baseline.json"
    assert _run(_report(tmp_path, EXISTING + [hit]), baseline, "--write-baseline") == 1
    # The hard-leg rule never enters the baseline, so it cannot be accepted by regenerating.
    assert "reportMissingImports" not in baseline.read_text(encoding="utf-8")


# --- the committed baseline is in the shape the script writes ---------------------------- #


def test_committed_baseline_is_the_scripts_own_output_shape():
    path = ROOT / "tests/lint/type_baseline.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = data["entries"]
    # PI-R4.3: a zero baseline ({"entries": {}}) is the goal once every error is fixed, not a
    # sign the gate was never measured. The script-written ``_about`` marker proves the file was
    # generated by --write-baseline; the shape checks below still hold for any entries present.
    assert "_about" in data, (
        "baseline must carry the script's _about marker (generated, not hand-edited)"
    )
    assert list(entries) == sorted(entries)
    for key, count in entries.items():
        file, rule, _message = key.split(" | ", 2)
        assert not Path(file).is_absolute(), key  # portable between a laptop and the runner
        assert rule not in type_gate.HARD_RULES, key
        assert not type_gate.is_zero_baseline(file), (
            f"zero-baseline module {file!r} must have 0 entries in type_baseline.json"
        )
        assert isinstance(count, int) and count >= 1, key


def test_zero_baseline_prefix_error_fails_hard_leg_without_write_baseline_hint(tmp_path, capsys):
    """PRD-100 HC-T13 (HC-R4.2): errors in ZERO_BASELINE_PREFIXES fail the hard leg, never advise
    --write-baseline, and are excluded from --write-baseline output."""
    planted = _diag(
        "mcp_server/meter.py",
        42,
        "reportArgumentType",
        'Argument of type "str" cannot be assigned to parameter of type "int"',
    )
    baseline = tmp_path / "type_baseline.json"
    assert _run(_report(tmp_path, EXISTING + [planted]), baseline) == 1
    # Wait: test with a valid existing baseline so missing-baseline hint doesn't fire
    valid_baseline = _baseline(tmp_path, EXISTING_BASELINE)
    capsys.readouterr()
    assert _run(_report(tmp_path, EXISTING + [planted]), valid_baseline) == 1
    out = capsys.readouterr().out
    assert "HARD LEG" in out
    assert "mcp_server/meter.py:42 reportArgumentType" in out
    assert "--write-baseline" not in out

    # Even if --write-baseline is run, ZERO_BASELINE_PREFIXES never enter type_baseline.json
    written = tmp_path / "written_baseline.json"
    assert _run(_report(tmp_path, EXISTING + [planted]), written, "--write-baseline") == 1
    assert "mcp_server/" not in written.read_text(encoding="utf-8")


def test_pi_r4_3_all_six_runtime_packages_are_zero_baseline(tmp_path, capsys):
    """PRD-101 PI-R4.3: with the baseline at zero, the prefix list is the only thing keeping
    the six runtime packages un-baselinable — pin the coverage so a quiet shrink cannot
    re-open them, and prove a planted error in a newly covered package fails the hard leg."""
    for pkg in ("gtm_core/", "agent/", "backend/", "mcp_server/", "cockpit/", "voice_mcp/"):
        assert pkg in type_gate.ZERO_BASELINE_PREFIXES, pkg
    planted = _diag(
        "gtm_core/ledger.py", 12, "reportArgumentType", 'Argument of type "str" cannot be assigned'
    )
    assert (
        _run(_report(tmp_path, EXISTING + [planted]), _baseline(tmp_path, EXISTING_BASELINE)) == 1
    )
    out = capsys.readouterr().out
    assert "HARD LEG" in out
    assert "gtm_core/ledger.py:12 reportArgumentType" in out


# --- the baseline ships in the public cut, so it never names a withheld file -------------- #


def _denylist(tmp_path: Path, monkeypatch, body: str) -> None:
    """Point the gate at a denylist of fictional tokens, the way the de-brand lint reads its own."""
    path = tmp_path / "denylist.txt"
    path.write_text(body, encoding="utf-8")
    monkeypatch.setenv("GTM_SAFE_SHARE_DENYLIST_FILE", str(path))


# Errors in two files the carve would withhold for their names: a `test_<tenant>_*.py` and an
# operator script named for a prior tenant (an `rtoken:`); both tokens are fictional.
WITHHELD = [
    _diag(
        "tests/contracts/test_zorbex_seats.py",
        3,
        "reportAttributeAccessIssue",
        '"non_buyer_of" is not a known attribute of module',
    ),
    _diag("scripts/oldco_stages.py", 5, "reportCallIssue", "Expected 1 positional argument"),
]


def test_withheld_file_errors_never_enter_the_baseline(tmp_path, monkeypatch, capsys):
    """The baseline is carved into the public cut while a tenant-named file is withheld from it,
    so the file's errors are set aside: not recorded, not counted as new, and the written baseline
    carries no tenant token. The console says how many were set aside."""
    _denylist(tmp_path, monkeypatch, "token: zorbex\nrtoken: oldco\nhost: zorbex\\.example\n")
    baseline = tmp_path / "type_baseline.json"
    assert _run(_report(tmp_path, EXISTING + WITHHELD), baseline, "--write-baseline") == 0
    text = baseline.read_text(encoding="utf-8")
    assert "zorbex" not in text and "oldco" not in text
    assert "pkg/alpha.py" in text  # the publishable errors are still recorded
    assert _run(_report(tmp_path, EXISTING + WITHHELD), baseline) == 0
    assert "2 in withheld file(s) not tracked" in capsys.readouterr().out


def test_withheld_file_still_fails_the_hard_leg(tmp_path, monkeypatch, capsys):
    """Setting a file aside is about what the baseline may NAME, not about what is checked: an
    unresolved import in a withheld file prints to the console (which ships nowhere) and fails."""
    _denylist(tmp_path, monkeypatch, "token: zorbex\n")
    hard = _diag(
        "tests/contracts/test_zorbex_seats.py",
        1,
        "reportMissingImports",
        'Import "nowhere" could not be resolved',
    )
    report = _report(tmp_path, EXISTING + WITHHELD + [hard])
    assert _run(report, _baseline(tmp_path, EXISTING_BASELINE)) == 1
    assert "test_zorbex_seats.py:1 reportMissingImports" in capsys.readouterr().out


def test_without_a_denylist_nothing_is_withheld(tmp_path, monkeypatch):
    """The public cut has no denylist (the export excludes it), so there every file is tracked."""
    monkeypatch.setenv("GTM_SAFE_SHARE_DENYLIST_FILE", str(tmp_path / "absent.txt"))
    baseline = tmp_path / "type_baseline.json"
    assert _run(_report(tmp_path, EXISTING + WITHHELD), baseline, "--write-baseline") == 0
    assert "test_zorbex_seats.py" in baseline.read_text(encoding="utf-8")


def test_a_short_token_matches_a_whole_path_component_only():
    """A three-letter slug is a substring of ordinary words, so it matches a path component
    (between `/`, `_`, `-` or `.`) and nothing else — the de-brand lint's own whole-word rule."""
    assert type_gate.names_a_tenant("tests/contracts/test_qza_seats.py", ["qza"])
    assert not type_gate.names_a_tenant("tests/contracts/test_qzax_seats.py", ["qza"])
    assert type_gate.names_a_tenant("scripts/Zorbex_Stages.py", ["zorbex"])
    assert not type_gate.names_a_tenant("pkg/alpha.py", ["zorbex", "qza"])


def test_t10c_the_ci_job_fails_the_build_on_a_finding():
    """T10 (c), exit criterion 4: the type gate FAILS CI on a new error; it is not advisory.

    The script exiting 1 is worth nothing if the job that runs it carries
    ``continue-on-error: true``: GitHub then reports the job green and a new unresolved import
    merges. The job earned gate status with green ``dev`` push runs (PRD-080 verification ledger,
    2026-11-16), so the advisory line is gone and must not come back. Whether the job is also a
    REQUIRED check on the branch is a GitHub branch-protection setting, not something this file
    can hold.
    """
    import yaml

    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/static-analysis.yml").read_text(encoding="utf-8")
    )
    job = workflow["jobs"]["pyright"]
    assert "continue-on-error" not in job, "the type gate job is advisory: a finding cannot fail CI"
    steps = [s for s in job["steps"] if "tests/lint/type_gate.py" in (s.get("run") or "")]
    assert len(steps) == 1, "exactly one step runs the type gate"
    assert "continue-on-error" not in steps[0], "the type gate step is advisory"


# --- PRD-110 OC-T5: AST-verified carved withheld-import exemption ------------------------- #


def _carve_fixture(tmp_path: Path) -> Path:
    gating = tmp_path / "gtm_core" / "gating.toml"
    gating.parent.mkdir(parents=True, exist_ok=True)
    gating.write_text(
        '[carve]\nexclude_mechanics = ["gtm_core/video_*", "gtm_core/creator_brief.py"]\n'
        'exclude_tests = ["tests/agent/test_tenant_transcripts.py"]\n',
        encoding="utf-8",
    )
    return tmp_path


def test_oc_t5_private_tree_never_exempts_guarded_withheld_import(tmp_path):
    """In the private tree (carved=False), a missing withheld import ALWAYS fails the hard leg."""
    root = _carve_fixture(tmp_path)
    src = root / "gtm_core" / "sample.py"
    src.write_text("try:\n    from .video_finish import x\nexcept ImportError:\n    x = None\n")
    diag = _diag(
        str(src), 2, "reportMissingImports", 'Import ".video_finish" could not be resolved'
    )
    hard, _, _ = type_gate.split_legs({"generalDiagnostics": [diag]}, carved=False, root=root)
    assert len(hard) == 1


def test_oc_t5_carved_tree_exempts_guarded_withheld_and_optional_infra_imports(tmp_path):
    """In a carved cut (carved=True), guarded imports of declared withheld mechanics, optional
    infra deps (redis/sentry_sdk), and guarded unknown-symbol imports pass the hard leg."""
    root = _carve_fixture(tmp_path)
    mod_a = root / "gtm_core" / "sub" / "mod_a.py"
    mod_a.parent.mkdir(parents=True, exist_ok=True)
    mod_a.write_text(
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    from sentry_sdk._types import EventProcessor\n"
        "try:\n"
        "    from ..video_finish import mux\n"
        "except ImportError:\n"
        "    mux = None\n"
        "try:\n"
        "    from gtm_core import creator_brief\n"
        "except ImportError:\n"
        "    creator_brief = None\n"
        "try:\n"
        "    from redis import Redis\n"
        "except ImportError:\n"
        "    Redis = None\n"
    )
    diags = [
        _diag(
            str(mod_a),
            3,
            "reportMissingImports",
            'Import "sentry_sdk._types" could not be resolved',
        ),
        _diag(
            str(mod_a), 5, "reportMissingImports", 'Import "..video_finish" could not be resolved'
        ),
        _diag(
            str(mod_a), 9, "reportAttributeAccessIssue", '"creator_brief" is unknown import symbol'
        ),
        _diag(str(mod_a), 13, "reportMissingImports", 'Import "redis" could not be resolved'),
    ]
    hard, rest, _ = type_gate.split_legs({"generalDiagnostics": diags}, carved=True, root=root)
    assert hard == []
    assert rest == []


def test_oc_t5_carved_tree_fails_unguarded_withheld_import(tmp_path):
    """Negative control: an UNGUARDED import of a withheld module still fails the hard leg."""
    root = _carve_fixture(tmp_path)
    src = root / "gtm_core" / "unguarded.py"
    src.write_text("from .video_finish import mux\n")
    diag = _diag(
        str(src), 1, "reportMissingImports", 'Import ".video_finish" could not be resolved'
    )
    hard, _, _ = type_gate.split_legs({"generalDiagnostics": [diag]}, carved=True, root=root)
    assert len(hard) == 1


def test_oc_t5_carved_tree_fails_guarded_non_withheld_typo(tmp_path):
    """Negative control: a guarded import of a non-withheld typo still fails the hard leg."""
    root = _carve_fixture(tmp_path)
    src = root / "gtm_core" / "typo.py"
    src.write_text("try:\n    import nowhere_typo_pkg\nexcept ImportError:\n    pass\n")
    diag = _diag(
        str(src), 2, "reportMissingImports", 'Import "nowhere_typo_pkg" could not be resolved'
    )
    hard, _, _ = type_gate.split_legs({"generalDiagnostics": [diag]}, carved=True, root=root)
    assert len(hard) == 1


def test_oc_t5_is_carved_tree_detection_and_missing_gating_fails_closed(tmp_path):
    """carved=None derives state from scripts/oss-export.sh presence, and missing/corrupt
    gating.toml fails closed (exempt=False)."""
    root = _carve_fixture(tmp_path)
    src = root / "gtm_core" / "sample.py"
    src.write_text("try:\n    from .video_finish import x\nexcept ImportError:\n    x = None\n")
    diag = _diag(
        str(src), 2, "reportMissingImports", 'Import ".video_finish" could not be resolved'
    )
    # Without scripts/oss-export.sh -> carved=True -> exempted.
    hard, _, _ = type_gate.split_legs({"generalDiagnostics": [diag]}, root=root)
    assert hard == []
    # With scripts/oss-export.sh -> carved=False -> fails hard leg.
    export_sh = root / "scripts" / "oss-export.sh"
    export_sh.parent.mkdir(parents=True, exist_ok=True)
    export_sh.write_text("#!/bin/bash\n")
    hard, _, _ = type_gate.split_legs({"generalDiagnostics": [diag]}, root=root)
    assert len(hard) == 1
    # Remove oss-export.sh AND corrupt/remove gating.toml -> fail-closed!
    export_sh.unlink()
    (root / "gtm_core" / "gating.toml").write_text("not valid toml === [", encoding="utf-8")
    hard, _, _ = type_gate.split_legs({"generalDiagnostics": [diag]}, root=root)
    assert len(hard) == 1
    (root / "gtm_core" / "gating.toml").unlink()
    hard, _, _ = type_gate.split_legs({"generalDiagnostics": [diag]}, root=root)
    assert len(hard) == 1


@pytest.mark.parametrize(
    ("case", "code", "line_no"),
    [
        (
            "except_handler",
            "try:\n    pass\nexcept ImportError:\n    from .video_finish import x\n",
            4,
        ),
        (
            "try_else",
            "try:\n    pass\nexcept ImportError:\n    pass\nelse:\n    from .video_finish import x\n",
            6,
        ),
        (
            "try_finally",
            "try:\n    pass\nexcept ImportError:\n    pass\nfinally:\n    from .video_finish import x\n",
            6,
        ),
        (
            "type_checking_else",
            "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    pass\nelse:\n    from .video_finish import x\n",
            5,
        ),
        (
            "def_inside_try",
            "try:\n    def f():\n        from .video_finish import x\nexcept ImportError:\n    pass\n",
            3,
        ),
        ("bare_except", "try:\n    from .video_finish import x\nexcept:\n    pass\n", 2),
        (
            "except_value_error",
            "try:\n    from .video_finish import x\nexcept ValueError:\n    pass\n",
            2,
        ),
        (
            "except_exception",
            "try:\n    from .video_finish import x\nexcept Exception:\n    pass\n",
            2,
        ),
    ],
)
def test_oc_t5_ast_guard_rejects_unguarded_branches_and_broad_except(tmp_path, case, code, line_no):
    """Negative controls: imports in except/else/finally/if TYPE_CHECKING else/def-in-try or
    under bare except/ValueError/Exception must NEVER be exempted."""
    root = _carve_fixture(tmp_path)
    src = root / "gtm_core" / f"{case}.py"
    src.write_text(code, encoding="utf-8")
    diag = _diag(
        str(src), line_no, "reportMissingImports", 'Import ".video_finish" could not be resolved'
    )
    hard, _, _ = type_gate.split_legs({"generalDiagnostics": [diag]}, carved=True, root=root)
    assert len(hard) == 1, f"{case} bypassed AST guard!"


def test_oc_t5_split_legs_respects_custom_root_for_zero_baseline_packages(tmp_path):
    """split_legs(..., root=tmp_path) resolves paths against root for ZERO_BASELINE_PREFIXES."""
    root = _carve_fixture(tmp_path)
    src = root / "gtm_core" / "typed_err.py"
    src.write_text("x: int = 'bad'\n", encoding="utf-8")
    diag = _diag(str(src), 1, "reportAssignmentType", 'Type "str" is not assignable to "int"')
    hard, rest, _ = type_gate.split_legs({"generalDiagnostics": [diag]}, carved=True, root=root)
    assert len(hard) == 1 and rest == []


def test_oc_t5_attribute_access_negative_control(tmp_path):
    """reportAttributeAccessIssue on a non-withheld symbol still fails hard leg."""
    root = _carve_fixture(tmp_path)
    src = root / "gtm_core" / "attr_bad.py"
    src.write_text(
        "try:\n    from gtm_core import missing_real_symbol\nexcept ImportError:\n    pass\n"
    )
    diag = _diag(
        str(src), 2, "reportAttributeAccessIssue", '"missing_real_symbol" is unknown import symbol'
    )
    hard, _, _ = type_gate.split_legs({"generalDiagnostics": [diag]}, carved=True, root=root)
    assert len(hard) == 1
