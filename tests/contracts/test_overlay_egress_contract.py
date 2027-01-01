"""The shipped CLAUDE.md must name every registered non-MCP egress module.

Why this exists
---------------
The public CLAUDE.md is an OSS *overlay* — a hand-maintained file outside the codegen
path, so nothing regenerates it when reality moves. Twice now its egress claim went
stale the same way: "you never make raw HTTP calls / zero backend egress" was written,
then a legitimate, allowlisted egress module was added (backend/oidc.py + push.py the
first time, gtm_core/dataset_fetch.py the second), and the overlay kept shipping the
old absolute claim. The de-brand lint can't see this (no tenant token involved) and
codegen-sync can't either (overlays aren't generated).

The §R6 semgrep rule's exclude list IS the machine-readable registry of deliberate
egress. This test holds the shipped doc to it: every file-level gtm_core/ or backend/
entry in that allowlist must be named in the CLAUDE.md that ships. Register a new
egress point without documenting it publicly → this fails in the same PR.

Runs identically in both trees: in the private repo the shipped doc is
oss/overlays/CLAUDE.md (paired with oss/overlays/.semgrep/gtm-invariants.yml); in the
public carve (where oss/ is never carved) the overlay has already become the root
CLAUDE.md and .semgrep/gtm-invariants.yml.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
RULE_ID = "gtm-no-raw-egress-in-brain"


def _shipped_claude_md() -> Path:
    overlay = REPO / "oss" / "overlays" / "CLAUDE.md"
    return overlay if overlay.exists() else REPO / "CLAUDE.md"


def _is_oss_context(doc_path: Path) -> bool:
    """True if testing the OSS overlay or running inside the carved OSS repo."""
    overlay = REPO / "oss" / "overlays" / "CLAUDE.md"
    if overlay.exists():
        return doc_path.resolve() == overlay.resolve()
    return not (REPO / "backend").exists()


def _semgrep_for_doc(doc_path: Path) -> Path:
    if _is_oss_context(doc_path):
        overlay_semgrep = REPO / "oss" / "overlays" / ".semgrep" / "gtm-invariants.yml"
        if overlay_semgrep.exists():
            return overlay_semgrep
    return REPO / ".semgrep" / "gtm-invariants.yml"


def _contract_packages_for_doc(doc_path: Path) -> tuple[str, ...]:
    if _is_oss_context(doc_path):
        return ("gtm_core/",)
    return ("gtm_core/", "backend/")


def _r6_rule_block(semgrep_path: Path) -> str:
    text = semgrep_path.read_text(encoding="utf-8")
    start = text.find(f"id: {RULE_ID}")
    assert start != -1, f"{RULE_ID} not found in {semgrep_path} — renamed? Update this test."
    rest = text[start:]
    nxt = re.search(r"\n\s*- id: ", rest)
    return rest[: nxt.start()] if nxt else rest


def _registered_egress_files(doc_path: Path) -> list[str]:
    """File-level (non-glob) exclude entries under the contract packages."""
    semgrep_path = _semgrep_for_doc(doc_path)
    packages = _contract_packages_for_doc(doc_path)
    block = _r6_rule_block(semgrep_path)
    entries = re.findall(r'-\s*"(/[^"*]+\.py)"', block)
    return sorted({e.lstrip("/") for e in entries if e.lstrip("/").startswith(packages)})


def _claude_mds() -> list[Path]:
    """The shipped doc, plus the root CLAUDE.md every session here loads. The root one drifted
    too (arch audit 2026-10-28: six registered modules unnamed) because only the overlay was
    held. In the public carve both resolve to the same file."""
    return sorted({_shipped_claude_md(), REPO / "CLAUDE.md"})


def test_the_r6_registry_is_where_this_test_expects_it():
    for doc_path in _claude_mds():
        files = _registered_egress_files(doc_path)
        # If the allowlist moves or empties, fail loudly rather than passing on nothing.
        assert files, (
            f"no file-level gtm_core//backend/ entries in §R6 allowlist for {doc_path} — moved?"
        )
        assert "gtm_core/dataset_fetch.py" in files  # the entry that motivated this contract


@pytest.mark.parametrize("doc_path", _claude_mds(), ids=lambda p: str(p.relative_to(REPO)))
def test_every_registered_egress_module_is_named_in_the_shipped_claude_md(doc_path):
    doc = doc_path.read_text(encoding="utf-8")
    registered = _registered_egress_files(doc_path)
    missing = [f for f in registered if f not in doc]
    assert not missing, (
        f"{doc_path} does not name registered egress module(s) {missing}. "
        "The doc claims all external I/O is MCP-only except a pinned, named set — "
        "a module in the §R6 allowlist but absent from the doc makes that claim false. "
        "Name it in the egress section (with its pinned destination) in the same PR that "
        "registers it."
    )


def test_registered_egress_modules_actually_exist():
    """A stale allowlist entry (module deleted, entry kept) would quietly widen §R6."""
    for doc_path in _claude_mds():
        missing = [f for f in _registered_egress_files(doc_path) if not (REPO / f).exists()]
        assert not missing, (
            f"§R6 allowlist for {doc_path} names module(s) that no longer exist: {missing}"
        )
