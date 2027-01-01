"""Contract (PRD-078 TI-R21 / T25, PRD-092 BD-R9 / BD-T19): the deploy and agent images start
from a digest-pinned base, install only hash-checked wheels, and are scanned for known CVEs by
a CI workflow.

Text tests, like T8 and T20 in test_mcp_image_posture.py: they read `deploy/Dockerfile.backend`,
`deploy/Dockerfile.mcp`, `Dockerfile`, and the scan workflow, never a built image. What each closes:

* A floating `FROM python:3.13-slim` resolves to whatever the registry serves at build time, so
  two builds of one commit can differ and a compromised or regressed upstream push lands silently.
  A `name:tag@sha256:<digest>` pins the bytes; the tag stays so a reader still sees the version,
  and Dependabot's docker ecosystem (`.github/dependabot.yml`, `/` and `/deploy`) moves each digest.
* `uv export --no-hashes` threw away the hashes uv.lock carries, so the install trusted the index
  for the bytes of every wheel. Exporting with hashes and installing with `--no-config --require-hashes`
  makes a wheel that does not match the lock a build failure (and `--no-config` stops `pyproject.toml`'s
  unpinned constraints/overrides from aborting `--require-hashes`).
* An exact YAML check on `image-scan.yml` ensures `Dockerfile` appears in `on.pull_request.paths`
  and in `strategy.matrix.include` (`image: agent`, `dockerfile: Dockerfile`) rather than passing
  via substring match against `deploy/Dockerfile.backend`.

Each check is also run against a mutated text that must fail it (§R18): a check that passes the
real file and the broken file alike is not a check.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
DOCKERFILES = ("deploy/Dockerfile.backend", "deploy/Dockerfile.mcp", "Dockerfile")
EXPECTED_MATRIX_ROWS = {
    "deploy/Dockerfile.backend": "backend",
    "deploy/Dockerfile.mcp": "mcp",
    "Dockerfile": "agent",
}
SCAN_WORKFLOW = ".github/workflows/image-scan.yml"
SCANNER = "aquasecurity/trivy-action"
SARIF_UPLOAD = "github/codeql-action/upload-sarif"
# The least-privilege set for a scan that uploads SARIF: read the checkout, write to code scanning,
# and `actions: read`, which GitHub documents as required by upload-sarif on a PRIVATE repository
# (this one). Anything wider — `contents: write` above all — is a gap.
SCAN_PERMISSIONS = {"actions": "read", "contents": "read", "security-events": "write"}

# `FROM [--platform=…] <ref> [AS <stage>]`; the ref is either an image or an earlier stage name.
_FROM_RE = re.compile(r"^FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?\s*$", re.IGNORECASE)
# `name:tag@sha256:<64 hex>` — the tag is required too, so the version stays readable.
_PINNED_RE = re.compile(r"^[a-z0-9][a-z0-9._/-]*:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}$")
_SHA_PINNED_ACTION_RE = re.compile(r"@[0-9a-f]{40}(\s|$)")


_REQ_INSTALL_RE = re.compile(
    r"\b(?:uv\s+)?pip\s+install\b.*(?:\s-r(?:\s|\S|$)|\s--requirement(?:=|\s|$))"
)
_UV_PIP_RE = re.compile(r"\buv\s+pip\s+install\b")
_NPM_INSTALL_RE = re.compile(r"\bnpm\s+(?:install|i|add)\b")
_FIRECRAWL_SPEC_RE = re.compile(r"""(?:^|[\s"'])(firecrawl-mcp(?:@[^\s"']+)?)""")
_EXACT_FIRECRAWL_RE = re.compile(r"^firecrawl-mcp@(\d+\.\d+\.\d+)$")
_REQUIRED_PR_BRANCHES = ("main", "dev")


def _read(rel: str) -> str:
    path = REPO / rel
    if not path.exists():
        pytest.skip(f"{rel} not present in OSS carve")
    return path.read_text(encoding="utf-8")


def _instructions(text: str) -> list[tuple[str, str]]:
    """``(INSTRUCTION, rest)`` with line continuations joined and comments dropped."""
    out: list[tuple[str, str]] = []
    buf = ""
    for raw in text.splitlines():
        line = raw.strip()
        # Skip comment lines even inside a `\` continuation so inline comments never split RUN.
        if line.startswith("#") or (not buf and not line):
            continue
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        buf += line
        head, _, rest = buf.partition(" ")
        out.append((head.upper(), rest.strip()))
        buf = ""
    if buf:
        head, _, rest = buf.partition(" ")
        out.append((head.upper(), rest.strip()))
    return out


def unpinned_bases(text: str) -> list[str]:
    """Every `FROM` ref that is neither `name:tag@sha256:<digest>` nor an earlier stage's name."""
    stages: set[str] = set()
    bad: list[str] = []
    for name, rest in _instructions(text):
        if name != "FROM":
            continue
        m = _FROM_RE.match(f"FROM {rest}")
        if not m:
            bad.append(rest)
            continue
        ref, stage = m.group(1), m.group(2)
        if ref not in stages and not _PINNED_RE.match(ref):
            bad.append(ref)
        if stage:
            stages.add(stage)
    return bad


def unhashed_installs(text: str) -> list[str]:
    """Shell commands in RUN lines that export without hashes or install a requirements file
    without `--require-hashes` (and `--no-config` for `uv pip install`)."""
    bad: list[str] = []
    for name, rest in _instructions(text):
        if name != "RUN":
            continue
        for cmd in (c.strip() for c in re.split(r"\s*(?:&&|\|\||;)\s*", rest)):
            if not cmd:
                continue
            if "--no-hashes" in cmd:
                bad.append(cmd)
            elif _REQ_INSTALL_RE.search(cmd) and (
                "--require-hashes" not in cmd
                or (_UV_PIP_RE.search(cmd) and "--no-config" not in cmd)
            ):
                bad.append(cmd)
    return bad


def _firecrawl_pin(label: str, text: str) -> tuple[str | None, list[str]]:
    """Extract the single exact ``firecrawl-mcp@X.Y.Z`` npm install pin from ``text``."""
    versions: set[str] = set()
    gaps: list[str] = []
    for name, rest in _instructions(text):
        if name != "RUN":
            continue
        for cmd in (c.strip() for c in re.split(r"\s*(?:&&|\|\||;)\s*", rest)):
            if not _NPM_INSTALL_RE.search(cmd):
                continue
            for spec in _FIRECRAWL_SPEC_RE.findall(cmd):
                m = _EXACT_FIRECRAWL_RE.match(spec)
                if m:
                    versions.add(m.group(1))
                else:
                    gaps.append(f"{label}: unpinned firecrawl-mcp install spec {spec!r}")
    if not versions and not gaps:
        gaps.append(f"{label}: missing npm install of firecrawl-mcp@<exact-semver>")
    elif len(versions) > 1:
        gaps.append(f"{label}: conflicting firecrawl-mcp pins {sorted(versions)}")
    pin = next(iter(versions)) if len(versions) == 1 and not gaps else None
    return pin, gaps


def firecrawl_mcp_parity_gaps(agent_text: str, backend_text: str) -> list[str]:
    """Ensure ``Dockerfile`` and ``deploy/Dockerfile.backend`` pin the same ``firecrawl-mcp``."""
    agent_ver, agent_gaps = _firecrawl_pin("Dockerfile", agent_text)
    backend_ver, backend_gaps = _firecrawl_pin("deploy/Dockerfile.backend", backend_text)
    gaps = [*agent_gaps, *backend_gaps]
    if agent_ver is not None and backend_ver is not None and agent_ver != backend_ver:
        gaps.append(
            "firecrawl-mcp version drift: "
            f"Dockerfile={agent_ver!r} vs deploy/Dockerfile.backend={backend_ver!r}"
        )
    return gaps


def _pr_trigger_gaps(data: dict) -> list[str]:
    """Check `on.pull_request.paths` and `branches` safely on parsed workflow YAML."""
    gaps: list[str] = []
    on_cfg = data.get(True) if True in data else data.get("on")
    pr_cfg = on_cfg.get("pull_request") if isinstance(on_cfg, dict) else None
    if not isinstance(pr_cfg, dict):
        return ["on.pull_request mapping is missing"]
    branches = pr_cfg.get("branches")
    if not isinstance(branches, list):
        gaps.append("on.pull_request.branches is missing")
    else:
        for branch in _REQUIRED_PR_BRANCHES:
            if branch not in branches:
                gaps.append(f"on.pull_request.branches does not include {branch}")
    pr_paths = pr_cfg.get("paths")
    if not isinstance(pr_paths, list):
        gaps.append("on.pull_request.paths is missing")
    else:
        for rel in DOCKERFILES:
            if rel not in pr_paths:
                gaps.append(f"on.pull_request.paths does not name exact {rel}")
    return gaps


def _scan_job_gaps(job: dict) -> list[str]:
    """Verify matrix rows, build step, scanner step, and SARIF upload live in the same job."""
    gaps: list[str] = []
    matrix_include = ((job.get("strategy") or {}).get("matrix") or {}).get("include") or []
    matrix_rows = [r for r in matrix_include if isinstance(r, dict)]
    by_dockerfile: dict[str, list[dict]] = {}
    for row in matrix_rows:
        df = row.get("dockerfile")
        if isinstance(df, str):
            by_dockerfile.setdefault(df, []).append(row)
    for rel, expected_image in EXPECTED_MATRIX_ROWS.items():
        rows = by_dockerfile.get(rel, [])
        if len(rows) != 1:
            gaps.append(
                f"matrix.include must contain 1 row with dockerfile={rel!r}, got {len(rows)}"
            )
        elif rows[0].get("image") != expected_image:
            gaps.append(
                f"matrix.include row for {rel} must set image={expected_image!r}, "
                f"got {rows[0].get('image')!r}"
            )

    raw_steps = job.get("steps")
    steps = [s for s in (raw_steps if isinstance(raw_steps, list) else []) if isinstance(s, dict)]
    unconditional_builds = [
        s
        for s in steps
        if "docker build" in str(s.get("run", ""))
        and ("$DOCKERFILE" in str(s.get("run", "")) or "matrix.dockerfile" in str(s.get("run", "")))
        and not s.get("if")
    ]
    if not unconditional_builds:
        gaps.append("no unconditional docker build step using $DOCKERFILE / matrix.dockerfile")

    scans = [s for s in steps if str(s.get("uses", "")).startswith(f"{SCANNER}@")]
    if not scans or not any(not s.get("if") for s in scans):
        gaps.append(f"no unconditional step uses {SCANNER}")
    for s in scans:
        if not _SHA_PINNED_ACTION_RE.search(str(s["uses"])):
            gaps.append(f"scanner step is not pinned to a full commit SHA: {s['uses']}")

    uploads = [s for s in steps if str(s.get("uses", "")).startswith(f"{SARIF_UPLOAD}@")]
    if not uploads or not any(not s.get("if") for s in uploads):
        gaps.append(
            f"no unconditional step uses {SARIF_UPLOAD}: findings would never reach the Security tab"
        )
    for s in uploads:
        if not _SHA_PINNED_ACTION_RE.search(str(s["uses"])):
            gaps.append(f"SARIF upload step is not pinned to a full commit SHA: {s['uses']}")
    return gaps


def scan_workflow_gaps(data: object) -> list[str]:
    """What a CI image-scan workflow must say to count as the T25 + BD-T19 scan step."""
    if not isinstance(data, dict):
        return ["workflow YAML must be a mapping"]
    gaps = _pr_trigger_gaps(data)

    jobs = data.get("jobs")
    dict_jobs = [j for j in jobs.values() if isinstance(j, dict)] if isinstance(jobs, dict) else []
    matrix_jobs = [
        j
        for j in dict_jobs
        if isinstance(j.get("strategy"), dict)
        and isinstance((j["strategy"].get("matrix") or {}).get("include"), list)
    ]
    if not matrix_jobs:
        gaps.append("no job defines strategy.matrix.include for image scanning")
    else:
        # Evaluate candidate matrix jobs and pick the closest match so one job must hold all checks.
        per_job = [_scan_job_gaps(j) for j in matrix_jobs]
        gaps.extend(min(per_job, key=len))

    perms = data.get("permissions")
    if perms != SCAN_PERMISSIONS:
        gaps.append(f"permissions must be exactly {SCAN_PERMISSIONS!r}, got {perms!r}")
    return gaps


# ── T25 & BD-T19 over the real files ────────────────────────────────────────────────────────


@pytest.mark.parametrize("rel", DOCKERFILES)
def test_t25_every_from_pins_a_digest(rel: str) -> None:
    bad = unpinned_bases(_read(rel))
    assert not bad, f"{rel}: FROM refs without a name:tag@sha256:<digest> pin: {bad}"


@pytest.mark.parametrize("rel", DOCKERFILES)
def test_t25_installs_are_hash_checked(rel: str) -> None:
    bad = unhashed_installs(_read(rel))
    assert not bad, f"{rel}: installs that trust the index for the bytes: {bad}"


def test_t25_ci_scans_all_images() -> None:
    _read(
        "deploy/Dockerfile.backend"
    )  # skip inside the carve, where the deploy surface is withheld
    path = REPO / SCAN_WORKFLOW
    assert path.exists(), f"{SCAN_WORKFLOW} is missing: nothing scans the deploy and agent images"
    raw = path.read_text(encoding="utf-8")
    gaps = scan_workflow_gaps(yaml.safe_load(raw))
    assert not gaps, f"{SCAN_WORKFLOW}: {gaps}"


def test_firecrawl_mcp_version_parity_between_agent_and_backend_images() -> None:
    gaps = firecrawl_mcp_parity_gaps(_read("Dockerfile"), _read("deploy/Dockerfile.backend"))
    assert not gaps, f"firecrawl-mcp image parity gaps: {gaps}"


# ── §R18 negative controls: each check fails the mutated text ────────────────────────────────

_DIGEST = "a" * 64
_GOOD_DOCKERFILE = f"""\
# a comment that mentions --no-hashes is prose, not an instruction
FROM python:3.13-slim@sha256:{_DIGEST} AS builder
RUN echo build
FROM python:3.13-slim@sha256:{_DIGEST}
COPY --from=builder /out /out
RUN uv export --frozen --no-emit-project -o /tmp/requirements.txt && \\
    uv pip install --system --no-cache --no-config --require-hashes -r /tmp/requirements.txt && \\
    uv pip install --system --no-cache --no-deps . && \\
    rm /tmp/requirements.txt
"""


def test_from_check_passes_pins_and_stage_refs_and_fails_everything_else() -> None:
    assert unpinned_bases(_GOOD_DOCKERFILE) == []
    assert unpinned_bases(_GOOD_DOCKERFILE + "FROM builder AS again\n") == []
    floating = _GOOD_DOCKERFILE.replace(
        f"FROM python:3.13-slim@sha256:{_DIGEST}\n", "FROM python:3.13-slim\n"
    )
    assert unpinned_bases(floating) == ["python:3.13-slim"]
    no_tag = _GOOD_DOCKERFILE.replace("python:3.13-slim@", "python@")
    assert len(unpinned_bases(no_tag)) == 2, "a digest with no tag hides the version from a reader"
    short = _GOOD_DOCKERFILE.replace(_DIGEST, "a" * 63)
    assert len(unpinned_bases(short)) == 2
    unknown_stage = _GOOD_DOCKERFILE + "FROM nosuchstage\n"
    assert unpinned_bases(unknown_stage) == ["nosuchstage"]
    # The stage ref is only good AFTER its `AS`: a forward reference is an unpinned image name.
    forward = "FROM builder\n" + _GOOD_DOCKERFILE
    assert unpinned_bases(forward) == ["builder"]


def test_install_check_passes_hashed_recipe_and_fails_each_weakening() -> None:
    assert unhashed_installs(_GOOD_DOCKERFILE) == []
    exported_bare = _GOOD_DOCKERFILE.replace(
        "--no-emit-project -o", "--no-emit-project --no-hashes -o"
    )
    assert [c for c in unhashed_installs(exported_bare) if "uv export" in c]
    installed_bare = _GOOD_DOCKERFILE.replace("--require-hashes ", "")
    assert [c for c in unhashed_installs(installed_bare) if "uv pip install" in c]
    installed_with_config = _GOOD_DOCKERFILE.replace("--no-config ", "")
    assert [c for c in unhashed_installs(installed_with_config) if "uv pip install" in c]
    # Inline `# comment` inside a multiline RUN block must not blind later commands.
    inline_comment = (
        f"FROM python:3.13-slim@sha256:{_DIGEST}\n"
        "RUN echo setup; \\\n"
        "    # comment inside multiline RUN\n"
        "    uv export --frozen --no-hashes -o /tmp/r.txt; \\\n"
        "    uv pip install -r/tmp/r.txt; \\\n"
        "    uv pip install --system --no-cache --no-config --require-hashes -r /tmp/r.txt\n"
    )
    bad_inline = unhashed_installs(inline_comment)
    assert any("uv export" in c for c in bad_inline)
    assert any("-r/tmp/r.txt" in c for c in bad_inline)
    req_variants = (
        f"FROM python:3.13-slim@sha256:{_DIGEST}\n"
        "RUN uv pip install --requirement /tmp/r.txt && pip install -r /tmp/r.txt\n"
    )
    assert len(unhashed_installs(req_variants)) == 2
    # The project install (`--no-deps .`) has no requirements file and no hash to require.
    assert not [c for c in unhashed_installs(_GOOD_DOCKERFILE) if "--no-deps ." in c]


_GOOD_WORKFLOW = {
    True: {
        "pull_request": {
            "branches": ["main", "dev"],
            "paths": [
                "Dockerfile",
                "deploy/Dockerfile.backend",
                "deploy/Dockerfile.mcp",
            ],
        }
    },
    "permissions": dict(SCAN_PERMISSIONS),
    "jobs": {
        "scan": {
            "strategy": {
                "matrix": {
                    "include": [
                        {"image": "backend", "dockerfile": "deploy/Dockerfile.backend"},
                        {"image": "mcp", "dockerfile": "deploy/Dockerfile.mcp"},
                        {"image": "agent", "dockerfile": "Dockerfile"},
                    ]
                }
            },
            "steps": [
                {"name": "build", "run": 'docker build -f "$DOCKERFILE" .'},
                {"uses": f"{SCANNER}@{'b' * 40} # v0.0.0", "with": {"image-ref": "x"}},
                {"uses": f"{SARIF_UPLOAD}@{'c' * 40} # v0.0.0"},
            ],
        }
    },
}


def _with_scan_job(**overrides: object) -> dict:
    return {
        **_GOOD_WORKFLOW,
        "jobs": {"scan": {**_GOOD_WORKFLOW["jobs"]["scan"], **overrides}},
    }


def test_scan_check_passes_a_complete_workflow_and_fails_each_omission() -> None:
    assert scan_workflow_gaps(_GOOD_WORKFLOW) == []
    build_step, scan_step, upload_step = _GOOD_WORKFLOW["jobs"]["scan"]["steps"]

    # BD-T19: omitting root Dockerfile fails even when deploy/Dockerfile.backend is present.
    missing_root_path = {
        **_GOOD_WORKFLOW,
        True: {
            "pull_request": {
                "branches": ["main", "dev"],
                "paths": ["deploy/Dockerfile.backend", "deploy/Dockerfile.mcp"],
            }
        },
    }
    assert scan_workflow_gaps(missing_root_path) == [
        "on.pull_request.paths does not name exact Dockerfile"
    ]
    missing_dev_branch = {
        **_GOOD_WORKFLOW,
        True: {
            "pull_request": {
                "branches": ["main"],
                "paths": _GOOD_WORKFLOW[True]["pull_request"]["paths"],
            }
        },
    }
    assert any("branches" in g for g in scan_workflow_gaps(missing_dev_branch))

    missing_agent_row = _with_scan_job(
        strategy={
            "matrix": {
                "include": [
                    {"image": "backend", "dockerfile": "deploy/Dockerfile.backend"},
                    {"image": "mcp", "dockerfile": "deploy/Dockerfile.mcp"},
                ]
            }
        }
    )
    assert any("dockerfile='Dockerfile'" in g for g in scan_workflow_gaps(missing_agent_row))

    wrong_agent_name = _with_scan_job(
        strategy={
            "matrix": {
                "include": [
                    {"image": "backend", "dockerfile": "deploy/Dockerfile.backend"},
                    {"image": "mcp", "dockerfile": "deploy/Dockerfile.mcp"},
                    {"image": "wrong-name", "dockerfile": "Dockerfile"},
                ]
            }
        }
    )
    assert any("image='agent'" in g for g in scan_workflow_gaps(wrong_agent_name))

    assert any(
        "docker build" in g
        for g in scan_workflow_gaps(_with_scan_job(steps=[scan_step, upload_step]))
    )
    assert any(
        SCANNER in g for g in scan_workflow_gaps(_with_scan_job(steps=[build_step, upload_step]))
    )
    assert any(
        SCANNER in g
        for g in scan_workflow_gaps(
            _with_scan_job(
                steps=[build_step, {**scan_step, "if": "matrix.image != 'agent'"}, upload_step]
            )
        )
    )
    tag_pinned = _with_scan_job(steps=[build_step, {"uses": f"{SCANNER}@v0.0.0"}, upload_step])
    assert any(
        "scanner step" in g and "full commit SHA" in g for g in scan_workflow_gaps(tag_pinned)
    )

    assert any(
        SARIF_UPLOAD in g for g in scan_workflow_gaps(_with_scan_job(steps=[build_step, scan_step]))
    )
    tag_upload = _with_scan_job(steps=[build_step, scan_step, {"uses": f"{SARIF_UPLOAD}@v4"}])
    assert any(
        "SARIF upload" in g and "full commit SHA" in g for g in scan_workflow_gaps(tag_upload)
    )

    split_jobs = {
        **_GOOD_WORKFLOW,
        "jobs": {
            "noop": {"strategy": _GOOD_WORKFLOW["jobs"]["scan"]["strategy"], "steps": []},
            "scan": {"steps": _GOOD_WORKFLOW["jobs"]["scan"]["steps"]},
        },
    }
    assert len(scan_workflow_gaps(split_jobs)) >= 3

    wide = {**_GOOD_WORKFLOW, "permissions": {**SCAN_PERMISSIONS, "contents": "write"}}
    assert any("permissions" in g for g in scan_workflow_gaps(wide))

    for bad_yaml in (None, {True: {"pull_request": ["main"]}}, {"jobs": {"broken": None}}):
        assert scan_workflow_gaps(bad_yaml)


def test_firecrawl_mcp_parity_check_fails_missing_unpinned_and_drifted_versions() -> None:
    pinned_agent = (
        f"FROM python:3.13-slim@sha256:{_DIGEST}\n"
        '# comment mentioning "firecrawl-mcp@9.9.9"\n'
        'RUN npm install -g "npm@11.21.3" && npm install -g docx "firecrawl-mcp@3.41.0" && '
        "command -v firecrawl-mcp\n"
    )
    pinned_backend = (
        f"FROM python:3.13-slim@sha256:{_DIGEST}\n"
        'RUN npm install -g "npm@11.21.3" && npm install -g "firecrawl-mcp@3.41.0" && '
        "node --version && command -v firecrawl-mcp\n"
    )
    assert firecrawl_mcp_parity_gaps(pinned_agent, pinned_backend) == []

    missing_backend = f"FROM python:3.13-slim@sha256:{_DIGEST}\nRUN echo no-node\n"
    assert any("missing" in g for g in firecrawl_mcp_parity_gaps(pinned_agent, missing_backend))

    for bad_spec in ("firecrawl-mcp", "firecrawl-mcp@latest", "firecrawl-mcp@^3.41.0"):
        unpinned = pinned_backend.replace("firecrawl-mcp@3.41.0", bad_spec)
        assert any("unpinned" in g for g in firecrawl_mcp_parity_gaps(pinned_agent, unpinned))

    drifted = pinned_backend.replace("3.41.0", "3.40.0")
    assert any("drift" in g for g in firecrawl_mcp_parity_gaps(pinned_agent, drifted))
