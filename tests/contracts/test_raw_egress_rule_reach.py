"""The §R6 raw-egress rule reaches every first-party Python directory, not only the ones it names.

WHY THIS EXISTS (2026-11-06). ``gtm-no-raw-egress-in-brain`` in ``.semgrep/gtm-invariants.yml``
listed four ``include`` roots. Two MCP server directories outside them, ``mcp_server/`` and
``mcp_servers/``, each imported ``httpx`` and made raw calls with a key from env. The rule was
green the whole time because neither directory was in scope, so the claim "any new raw-egress
import fails CI" was true for four packages of six. A guard that only scans the roots someone
remembered to list goes stale the day a new directory lands.

Two checks, both reading the rule file itself so there is one list, never a copy:

* every top-level directory holding tracked Python is either in the rule's ``include`` or in
  :data:`OUT_OF_SCOPE` below with a reason, so a new directory has to be classified;
* an AST walk of every included directory finds HTTP-client imports only in files the rule's
  ``exclude`` registers. It sees lazy in-function imports too, and it fails on the test machine
  rather than waiting for the semgrep job.

ONE COPY DOES EXIST (2026-11-16). The public cut does not ship that rule file, because it names
modules the cut withholds. ``scripts/oss-export.sh`` replaces it with
``oss/overlays/.semgrep/gtm-invariants.yml``, which is kept by hand. Five days after the copy was
written the rule gained ``/cockpit/**`` and the copy did not. Nothing here read the copy, so the
public cut's rule never scanned a package the cut ships. A third check now holds the copy to the
original: the same rules, with only the path entries for files the cut does not ship left out.
Inside the public cut the copy IS ``.semgrep/gtm-invariants.yml``, so the two checks above read it
directly and the third is skipped (``private_tree``).
"""

from __future__ import annotations

import ast
import fnmatch
import subprocess
from functools import cache
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
RULES = REPO / ".semgrep" / "gtm-invariants.yml"
#: What the public cut ships in place of RULES. Absent inside the cut, where it has become RULES.
PUBLIC_RULES = REPO / "oss" / "overlays" / ".semgrep" / "gtm-invariants.yml"
RULE_ID = "gtm-no-raw-egress-in-brain"

#: Same four libraries the rule's patterns name.
HTTP_CLIENTS = ("httpx", "requests", "aiohttp", "urllib.request")

#: Top-level directories with Python that the rule deliberately does not scan. None of them is
#: loaded by a run, a backend request or an MCP server.
OUT_OF_SCOPE = {
    "tests": "test code; talks to fakes and, in the live suites, to staging by design",
    "evals": "offline evaluation fixtures and isolated Inspect AI tasks (PRD-102); never imported by runtime, withheld from OSS carve",
    "scripts": "operator and CI tooling (smoke tests, seeding); run by hand or by a workflow, never imported by the runtime",
    "deploy": "image build helpers, the mock-vendor test service, and (PRD-108 ES-R1) "
    "deploy/sandboxd/ — a separate non-root process the worker talks to over a Unix socket, never "
    "imported by a run. Its httpx use is an AF_UNIX transport to /var/run/docker.sock: local IPC to "
    "the host's own daemon, no hostname, no port and no third-party processor, so it is not the "
    "external egress §R6 governs and needs no entry in the rule's exclude list.",
    "docker": "sidecar image build helpers",
    "tools": "mutation-testing harness",
    "systemd": "host scripts run by systemd units as root (backup-age.py, PRD-087: stdlib age "
    "arithmetic for the backup drill); never imported by the runtime or a run, no network",
    "identity": "operator-run renderer of person voice blocks into profile copies; no network",
    "profiles": "tenant data, never scanned (§R9); its build helpers are operator-run",
    ".agents": "local coding-agent hooks for developers, not the engine",
    ".claude": "local coding-agent hooks for developers, not the engine",
}


def _rule() -> dict:
    rules = yaml.safe_load(RULES.read_text(encoding="utf-8"))["rules"]
    (rule,) = [r for r in rules if r["id"] == RULE_ID]
    return rule


def _roots(globs: list[str]) -> set[str]:
    return {g.strip("/").split("/")[0] for g in globs}


def _matches(rel: str, glob: str) -> bool:
    pattern = glob.lstrip("/")
    if pattern.endswith("/**"):
        return fnmatch.fnmatch(rel, pattern[:-3] + "/*")
    return fnmatch.fnmatch(rel, pattern)


def _python_dirs() -> set[str]:
    tracked = subprocess.run(
        ["git", "ls-files", "*.py"], cwd=REPO, capture_output=True, text=True, check=True
    ).stdout.split()
    return {p.split("/")[0] for p in tracked if "/" in p}


@cache
def _http_importers(root: str) -> dict[str, int]:
    found: dict[str, int] = {}
    for path in sorted((REPO / root).rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                names = [node.module]
            else:
                continue
            if any(n == lib or n.startswith(lib + ".") for n in names for lib in HTTP_CLIENTS):
                found.setdefault(path.relative_to(REPO).as_posix(), node.lineno)
    return found


def test_every_python_directory_is_scanned_or_excused():
    included = _roots(_rule()["paths"]["include"])
    unclassified = sorted(_python_dirs() - included - set(OUT_OF_SCOPE))
    assert not unclassified, (
        f"top-level director{'y' if len(unclassified) == 1 else 'ies'} {unclassified} hold Python "
        f"that the §R6 rule `{RULE_ID}` never scans. Add each to the rule's `include` in "
        ".semgrep/gtm-invariants.yml, or to OUT_OF_SCOPE here with the reason no run loads it."
    )
    both = sorted(included & set(OUT_OF_SCOPE))
    assert not both, f"{both} are both scanned and excused: drop them from OUT_OF_SCOPE"


def test_raw_http_imports_only_in_registered_modules():
    rule = _rule()
    excludes = rule["paths"]["exclude"]
    unregistered = []
    for root in sorted(_roots(rule["paths"]["include"])):
        for rel, line in _http_importers(root).items():
            if not any(_matches(rel, g) for g in excludes):
                unregistered.append(f"{rel}:{line}")
    assert not unregistered, (
        f"raw HTTP-client import outside the registered §R6 exceptions: {unregistered}. Route the "
        "call through an MCP tool, or register the file in the rule's `exclude` with its reason."
    )


@pytest.mark.parametrize(
    "module",
    [
        # Ships in the public cut too, so this guard stays alive there.
        # It stands in for mcp_servers/web_extract_mcp.py, which stopped importing an HTTP client
        # on 2026-11-07 (its paid fallback was removed; its fetches go through the guard).
        "gtm_core/ssrf_guard.py",
        # Their directories are withheld from the public cut. In the private tree a missing one
        # is still a failure: a renamed directory is what this test exists to catch.
        pytest.param("mcp_server/server.py", marks=pytest.mark.private_tree),
        pytest.param("backend/oidc.py", marks=pytest.mark.private_tree),
    ],
)
def test_the_scan_still_sees_the_registered_mcp_servers(module):
    """Guards the two checks above against going vacuous (a renamed directory, a broken glob)."""
    rule = _rule()
    root = module.split("/")[0]
    seen = _http_importers(root) if root in _roots(rule["paths"]["include"]) else {}
    assert module in seen, f"the scan no longer sees {module}, which does import an HTTP client"
    assert any(_matches(module, g) for g in rule["paths"]["exclude"]), module


def _shipped_paths() -> list[str]:
    """Every path the public cut holds, read from the export script and never restated here."""
    # Imported here, not at the top: both read files only the private tree has.
    from gtm_core.gating import stub_list
    from tests.lint import carve_surface_check as carve

    surface = carve.parse_surface(REPO, stubbed=stub_list())
    overlay = surface.overlay_root + "/"
    return [p.as_posix().removeprefix(overlay) for p in carve.shipped_files(REPO, surface)]


@pytest.mark.private_tree
def test_the_public_rule_file_is_the_private_one_minus_what_does_not_ship():
    shipped = _shipped_paths()

    def ships(glob: str) -> bool:
        return any(_matches(rel, glob) for rel in shipped)

    private = yaml.safe_load(RULES.read_text(encoding="utf-8"))["rules"]
    public = yaml.safe_load(PUBLIC_RULES.read_text(encoding="utf-8"))["rules"]
    ids = [r["id"] for r in private]
    assert [r["id"] for r in public] == ids, (
        "oss/overlays/.semgrep/gtm-invariants.yml must hold the same rules, in the same order, "
        f"as .semgrep/gtm-invariants.yml: {ids}. Add, drop or reorder rules there to match."
    )
    fixes = []
    for want, got in zip(private, public, strict=True):
        rid = want["id"]
        for key in sorted((set(want) | set(got)) - {"paths", "id"}):
            if want.get(key) != got.get(key):
                fixes.append(f"{rid}: copy `{key}` from the private rule, it differs")
        for side in ("include", "exclude"):
            have = set(got.get("paths", {}).get(side, []))
            need = {g for g in want.get("paths", {}).get(side, []) if ships(g)}
            for g in sorted(need - have):
                fixes.append(f'{rid}: add `- "{g}"` to `{side}` (the cut ships files it matches)')
            for g in sorted(have - need):
                why = "the private rule lacks it" if ships(g) else "nothing the cut ships matches"
                fixes.append(f'{rid}: remove `- "{g}"` from `{side}` ({why})')
    assert not fixes, (
        "oss/overlays/.semgrep/gtm-invariants.yml is the rule file the public cut scans with, and "
        "it no longer matches .semgrep/gtm-invariants.yml. It must be the same rules, with only "
        "the path entries for files the cut does not ship left out. In the overlay file:\n  "
        + "\n  ".join(fixes)
    )
