"""PRD-075 A1-R4 / test plan T33 (cleanup half), T42(d): the product-copy cleanup.

Before A1 a product folder got its own copy of the company's ICP, market-scan config and gift-artifact
bank even when the body was identical. The resolver prefers a product copy, so such a copy shadows
every later edit of the company file (F1). Onboarding no longer writes them; this command finds the
ones already on disk. By default it only REPORTS. ``--apply`` removes a copy whose BODY (frontmatter
ignored, so a differing ``refreshed:`` stamp does not count) equals the company file's, keeps every
other file, snapshots what it removes first, and records a marker. It needs both roots named; it never
guesses a target. Fictional names only.
"""

from __future__ import annotations

import json

import pytest

from gtm_core import product_copies

COMPANY_ICP = "---\nsource: onboarding\nrefreshed: 2026-01-05\nreview: 90d\n---\n# ICP\n\nVP Eng.\n"
SAME_BODY_OTHER_STAMP = (
    "---\nsource: onboarding\nrefreshed: 2026-03-09\nreview: 90d\n---\n# ICP\n\nVP Eng.\n"
)
OWN_BODY = "---\nsource: onboarding\nrefreshed: 2026-01-05\nreview: 90d\n---\n# ICP\n\nCFO, for this product.\n"


@pytest.fixture
def tree(tmp_path):
    profiles, content = tmp_path / "profiles", tmp_path / "content"
    company = profiles / "acme"
    (company / "knowledge").mkdir(parents=True)
    (company / "knowledge" / "icp-personas.md").write_text(COMPANY_ICP)
    (company / "knowledge" / "market-scan-config.md").write_text("# scan\n")
    for slug in ("alpha", "beta", "gamma"):
        (company / "products" / slug).mkdir(parents=True)
    (company / "products" / "alpha" / "icp-personas.md").write_text(COMPANY_ICP)  # identical
    (company / "products" / "beta" / "icp-personas.md").write_text(SAME_BODY_OTHER_STAMP)
    (company / "products" / "gamma" / "icp-personas.md").write_text(OWN_BODY)  # its own
    (company / "products" / "gamma" / "PRODUCT.md").write_text("# gamma\n")  # not a copy
    (company / "products" / "alpha" / "market-scan-config.md").write_text("# scan\r\n")  # CRLF only
    content.mkdir()
    return type("T", (), {"profiles": profiles, "content": content, "company": company})


def _run(tree, *flags):
    return product_copies.main(
        [
            "--profile",
            "acme",
            "--profiles-root",
            str(tree.profiles),
            "--content-root",
            str(tree.content),
            *flags,
        ]
    )


def _files(tree) -> set[str]:
    return {p.relative_to(tree.company).as_posix() for p in tree.company.rglob("*") if p.is_file()}


def test_by_default_it_only_reports(tree, capsys):
    before = _files(tree)
    assert _run(tree) == 0
    out = capsys.readouterr().out
    assert "products/alpha/icp-personas.md" in out and "products/beta/icp-personas.md" in out
    removable, kept = out.split("own body (kept):")
    assert (
        "products/gamma/icp-personas.md" in kept
        and "products/gamma/icp-personas.md" not in removable
    )
    assert _files(tree) == before
    assert not (tree.content / "acme" / ".product-copies-cleaned").exists()


def test_scan_separates_identical_copies_from_ones_with_their_own_body(tree):
    found = product_copies.scan("acme", profiles_root=tree.profiles)
    by = {(c.slug, c.name): c.identical for c in found}
    assert by == {
        ("alpha", "icp-personas.md"): True,
        ("alpha", "market-scan-config.md"): True,  # a line-ending difference is not a difference
        ("beta", "icp-personas.md"): True,  # only the refreshed stamp differs
        ("gamma", "icp-personas.md"): False,
    }


def test_apply_removes_only_identical_copies_and_keeps_everything_else(tree):
    assert _run(tree, "--apply") == 0
    left = _files(tree)
    assert "products/alpha/icp-personas.md" not in left
    assert "products/alpha/market-scan-config.md" not in left
    assert "products/beta/icp-personas.md" not in left
    assert "products/gamma/icp-personas.md" in left, "a copy with its own body is never touched"
    assert "products/gamma/PRODUCT.md" in left
    assert "knowledge/icp-personas.md" in left, "the company file is never touched"
    assert (tree.company / "products" / "alpha").is_dir(), "the product folder stays"


def test_apply_snapshots_what_it_removes_before_removing_it(tree):
    _run(tree, "--apply")
    marker = json.loads((tree.content / "acme" / ".product-copies-cleaned").read_text())
    assert {r["path"] for r in marker["removed"]} == {
        "products/alpha/icp-personas.md",
        "products/alpha/market-scan-config.md",
        "products/beta/icp-personas.md",
    }
    for entry in marker["removed"]:
        saved = tree.content / "acme" / "product-copies-removed" / entry["saved_as"]
        assert saved.is_file() and saved.read_text(), entry


def test_apply_is_idempotent_and_the_marker_never_gates_a_rerun(tree):
    _run(tree, "--apply")
    state = _files(tree)
    assert _run(tree, "--apply") == 0
    assert _files(tree) == state
    # a legacy copy that appears after the marker was written is still found
    (tree.company / "products" / "gamma" / "market-scan-config.md").write_text("# scan\n")
    _run(tree, "--apply")
    assert "products/gamma/market-scan-config.md" not in _files(tree)


@pytest.mark.parametrize("missing", ["--profiles-root", "--content-root", "--profile"])
def test_every_target_must_be_named_and_none_is_guessed(tree, missing):
    argv = [
        "--profile",
        "acme",
        "--profiles-root",
        str(tree.profiles),
        "--content-root",
        str(tree.content),
    ]
    i = argv.index(missing)
    with pytest.raises(SystemExit):
        product_copies.main(argv[:i] + argv[i + 2 :])
    assert "products/alpha/icp-personas.md" in _files(tree)


def test_a_product_folder_that_is_a_link_is_never_followed(tree, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "icp-personas.md").write_text(COMPANY_ICP)
    link = tree.company / "products" / "delta"
    link.symlink_to(outside)
    _run(tree, "--apply")
    assert (outside / "icp-personas.md").exists()


def test_a_held_company_lock_refuses_and_removes_nothing(tree):
    from gtm_core.locks import profile_lock

    before = _files(tree)
    with profile_lock(tree.content, "acme"):
        assert _run(tree, "--apply") == 3
    assert _files(tree) == before


def test_an_unlisted_name_is_never_a_candidate(tree):
    (tree.company / "knowledge" / "voice.md").write_text("# v\n")
    (tree.company / "products" / "alpha" / "voice.md").write_text("# v\n")
    _run(tree, "--apply")
    assert "products/alpha/voice.md" in _files(tree)
