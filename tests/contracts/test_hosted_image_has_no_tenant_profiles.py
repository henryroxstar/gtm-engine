"""PRD-081 GE-R6 item 4 (T8a / F-25): hosted image copies only ``profiles/_template``.

``deploy/Dockerfile.backend`` previously ran ``COPY profiles/ profiles/``, baking every
operator company directory from the private repository into the hosted backend image and
seeding the named ``profiles`` volume on first container boot. Hosted workspaces store
their company trees under ``/app/data/workspaces/<ws_id>/profiles/<slug>/`` and only read
``/app/profiles/_template/`` when scaffolding a new company profile.

This contract enforces both halves of ``T8a``:
1. ``deploy/Dockerfile.backend`` copies ``profiles/_template`` and no other ``profiles``
   path (with §R18 negative controls).
2. ``scripts/oss-export.sh`` lets only ``profiles/_template`` reach the public carve: the
   whole-tree allowlist omits ``profiles``, the only ``$ROOT/profiles/...`` source it copies
   is ``_template``, and its §6 invariant loop refuses any other profile directory.

Half 2 is a static read of the script, not a ``--carve-only`` run. A measured carve on a
developer laptop took about 54 s wall / 187 s CPU, wrote about 40 MB under ``tmp``, and
needs ``gitleaks``, ``rsync`` and a clean tree (or ``ALLOW_DIRTY=1``); it also fails on any
unrelated carve gate, which would make this contract red for reasons it does not own. The
script's own §6 loop is the runtime check on every real carve; this test pins the text that
makes that loop and the single ``_template`` copy exist.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BACKEND_DOCKERFILE = REPO / "deploy" / "Dockerfile.backend"
OSS_EXPORT_SCRIPT = REPO / "scripts" / "oss-export.sh"

_TEMPLATE_RSYNC_SRC = "$ROOT/profiles/_template/"
_TEMPLATE_RSYNC_DST = "$DEST/profiles/_template/"
_INVARIANT_LOOP_SRC = "$ROOT/profiles/*/"
_INVARIANT_SKIP = '[ "$name" = "_template" ] && continue'
_INVARIANT_REFUSE = '[ -e "$DEST/profiles/$name" ]'

# The volume seed, and the copy outside the volume that onboarding reads (#1079).
_ALLOWED_COPIES = (
    ("profiles/_template", "profiles/_template"),
    ("profiles/_template", "scaffold/_template"),
)


def _norm_copy_token(raw: str) -> str:
    val = raw.strip().strip("'\"")
    val = val.removeprefix("./").removeprefix("/app/")
    return val.rstrip("/")


def find_dockerfile_profile_copy_violations(dockerfile_text: str) -> list[str]:
    """Return violations if Dockerfile COPY lines copy anything under ``profiles`` except ``profiles/_template``."""
    profile_copies: list[tuple[str, str, str]] = []
    for raw in dockerfile_text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^COPY\s+(?:--\S+\s+)*(\S+)\s+(\S+)\s*$", line, re.IGNORECASE)
        if not m:
            continue
        src = _norm_copy_token(m.group(1))
        dst = _norm_copy_token(m.group(2))
        if (
            src == "profiles"
            or src.startswith("profiles/")
            or dst == "profiles"
            or dst.startswith("profiles/")
        ):
            profile_copies.append((src, dst, line))

    copied = {(src, dst) for src, dst, _ in profile_copies}
    violations = [
        f"missing COPY {src}/ {dst}/" for src, dst in _ALLOWED_COPIES if (src, dst) not in copied
    ]
    for src, dst, raw_line in profile_copies:
        if (src, dst) not in _ALLOWED_COPIES:
            violations.append(
                f"forbidden profiles COPY in Dockerfile.backend: {raw_line!r} "
                f"(resolved src={src!r}, dst={dst!r}; only {_ALLOWED_COPIES} is allowed)"
            )
    return violations


def _shell_lines(script_text: str) -> list[str]:
    """Non-comment, non-blank lines of a shell script, stripped."""
    out: list[str] = []
    for raw in script_text.splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


def find_oss_export_profile_leaks(script_text: str) -> list[str]:
    """Static check that ``scripts/oss-export.sh`` lets only ``profiles/_template`` into the carve."""
    violations: list[str] = []

    m = re.search(r"ALLOW_DIRS=\((.*?)\)", script_text, re.DOTALL)
    if m is None:
        violations.append("ALLOW_DIRS=( ... ) not found in oss-export.sh")
    elif "profiles" in m.group(1).split():
        violations.append("ALLOW_DIRS carves the whole profiles/ tree")

    lines = _shell_lines(script_text)
    template_copy_seen = False
    for line in lines:
        # Every `$ROOT/profiles/...` reference on an executable line, quotes stripped.
        refs = [t.replace('"', "") for t in re.findall(r'"?\$ROOT"?/profiles/[^\s";]*"?', line)]
        if not refs:
            continue
        if refs == [_INVARIANT_LOOP_SRC] and line.startswith("for "):
            continue
        if (
            refs == [_TEMPLATE_RSYNC_SRC]
            and line.startswith("rsync ")
            and f'"{_TEMPLATE_RSYNC_DST}"' in line
        ):
            template_copy_seen = True
            continue
        violations.append(f"oss-export.sh reads a profiles path other than _template: {line!r}")

    if not template_copy_seen:
        violations.append(
            f"oss-export.sh never copies {_TEMPLATE_RSYNC_SRC!r} to {_TEMPLATE_RSYNC_DST!r}"
        )

    loop_present = any(
        line.startswith("for ") and _INVARIANT_LOOP_SRC in line.replace('"', "") for line in lines
    )
    skip_present = any(_INVARIANT_SKIP in line for line in lines)
    refuse_present = any(_INVARIANT_REFUSE in line and "exit 1" in line for line in lines)
    if not (loop_present and skip_present and refuse_present):
        violations.append(
            "oss-export.sh §6 invariant loop is missing or weakened "
            f"(loop={loop_present}, template_skip={skip_present}, refuse_exit={refuse_present})"
        )
    return violations


def test_backend_dockerfile_copies_only_profiles_template() -> None:
    if not BACKEND_DOCKERFILE.exists():
        pytest.skip("deploy/Dockerfile.backend not present in OSS carve")
    text = BACKEND_DOCKERFILE.read_text(encoding="utf-8")
    violations = find_dockerfile_profile_copy_violations(text)
    assert not violations, "\n".join(violations)


def test_backend_dockerfile_profiles_check_negative_controls() -> None:
    """§R18 negative controls: whole-tree COPY, tenant-slug COPY, and missing _template must fail."""
    whole_tree = "FROM python:3.13-slim\nCOPY profiles/ profiles/\n"
    assert find_dockerfile_profile_copy_violations(whole_tree), (
        "checker failed to flag whole-tree 'COPY profiles/ profiles/'"
    )

    tenant_slug = (
        "FROM python:3.13-slim\n"
        "COPY profiles/_template/ profiles/_template/\n"
        "COPY profiles/fictional-tenant/ profiles/fictional-tenant/\n"
    )
    assert find_dockerfile_profile_copy_violations(tenant_slug), (
        "checker failed to flag tenant directory 'COPY profiles/fictional-tenant/'"
    )

    missing_template = "FROM python:3.13-slim\nCOPY backend/ backend/\n"
    assert find_dockerfile_profile_copy_violations(missing_template), (
        "checker failed to flag missing 'COPY profiles/_template/'"
    )

    seed_only = "FROM python:3.13-slim\nCOPY profiles/_template/ profiles/_template/\n"
    assert find_dockerfile_profile_copy_violations(seed_only), (
        "checker failed to flag an image with no template outside the volume (#1079)"
    )

    tenant_in_scaffold = seed_only + (
        "COPY profiles/_template/ scaffold/_template/\n"
        "COPY profiles/fictional-tenant/ scaffold/fictional-tenant/\n"
    )
    assert find_dockerfile_profile_copy_violations(tenant_in_scaffold)

    valid = seed_only + "COPY profiles/_template/ scaffold/_template/\n"
    assert find_dockerfile_profile_copy_violations(valid) == []


@pytest.mark.private_tree
def test_oss_export_script_carves_only_template_profile() -> None:
    if not OSS_EXPORT_SCRIPT.exists():
        pytest.skip("scripts/oss-export.sh not present in OSS carve")
    text = OSS_EXPORT_SCRIPT.read_text(encoding="utf-8")
    violations = find_oss_export_profile_leaks(text)
    assert not violations, "\n".join(violations)


@pytest.mark.private_tree
def test_oss_export_profiles_check_negative_controls() -> None:
    """§R18 negative controls: each mutation of the real script must be flagged."""
    if not OSS_EXPORT_SCRIPT.exists():
        pytest.skip("scripts/oss-export.sh not present in OSS carve")
    text = OSS_EXPORT_SCRIPT.read_text(encoding="utf-8")
    assert find_oss_export_profile_leaks(text) == [], "real script must pass before mutating it"

    whole_tree = text.replace("ALLOW_DIRS=(\n", "ALLOW_DIRS=(\n  profiles\n", 1)
    assert whole_tree != text
    assert any("ALLOW_DIRS" in v for v in find_oss_export_profile_leaks(whole_tree)), (
        "checker failed to flag 'profiles' added to ALLOW_DIRS"
    )

    extra_copy = text.replace(
        f'"{_TEMPLATE_RSYNC_SRC}" "{_TEMPLATE_RSYNC_DST}"',
        f'"{_TEMPLATE_RSYNC_SRC}" "{_TEMPLATE_RSYNC_DST}"\n'
        'rsync -a "$ROOT/profiles/fictional-tenant/" "$DEST/profiles/fictional-tenant/"',
        1,
    )
    assert extra_copy != text
    assert any("fictional-tenant" in v for v in find_oss_export_profile_leaks(extra_copy)), (
        "checker failed to flag an rsync of a second profile directory"
    )

    no_template = text.replace(
        f'"{_TEMPLATE_RSYNC_SRC}" "{_TEMPLATE_RSYNC_DST}"', '"$ROOT/plugin/" "$DEST/plugin/"', 1
    )
    assert no_template != text
    assert any("never copies" in v for v in find_oss_export_profile_leaks(no_template)), (
        "checker failed to flag the missing _template copy"
    )

    no_loop = text.replace(_INVARIANT_SKIP, '[ "$name" = "fictional-tenant" ] && continue', 1)
    assert no_loop != text
    assert any("invariant loop" in v for v in find_oss_export_profile_leaks(no_loop)), (
        "checker failed to flag a weakened §6 invariant loop"
    )
