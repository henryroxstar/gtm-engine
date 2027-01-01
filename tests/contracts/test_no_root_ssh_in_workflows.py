"""HC-T15 / PRD-100 HC-R6.1 (#821): Non-root SSH across all workflows & gtm-install-systemd safety."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS_DIR = REPO / ".github" / "workflows"
INSTALL_WRAPPER = REPO / "deploy" / "gtm-install-systemd"
BASELINE_SCRIPT = REPO / "deploy" / "check-host-baseline.sh"


def test_zero_workflows_use_root_ssh_or_retired_vps_ssh_key() -> None:
    if not WORKFLOWS_DIR.is_dir():
        pytest.skip(".github/workflows not present in OSS carve")
    yml_files = sorted(WORKFLOWS_DIR.glob("*.yml"))
    assert yml_files, "expected GitHub workflow files"
    for wf in yml_files:
        text = wf.read_text(encoding="utf-8")
        assert "secrets.VPS_SSH_KEY" not in text, (
            f"{wf.name} still consumes retired root secrets.VPS_SSH_KEY"
        )
        doc = yaml.safe_load(text) or {}
        for job_name, job in (doc.get("jobs") or {}).items():
            for step in job.get("steps") or []:
                with_cfg = step.get("with") or {}
                if "username" in with_cfg:
                    user = str(with_cfg["username"]).strip()
                    assert user != "root", f"{wf.name}:{job_name} still uses username: root"


def test_deploy_yml_uses_non_root_token_files_systemd_wrapper_and_docker_prune() -> None:
    deploy_wf = WORKFLOWS_DIR / "deploy.yml"
    if not deploy_wf.is_file():
        pytest.skip("deploy.yml not present in OSS carve")
    text = deploy_wf.read_text(encoding="utf-8")
    doc = yaml.safe_load(text)
    step = doc["jobs"]["deploy"]["steps"][0]
    assert step["with"]["username"] == "gtm-deploy-prd"
    assert step["with"]["key"] == "${{ secrets.PROD_SSH_KEY }}"

    matrix = doc["jobs"]["deploy"]["strategy"]["matrix"]["include"]
    token_files = {row["name"]: row["token_file"] for row in matrix}
    assert token_files == {
        "prod": "/etc/gtm/doppler-token-prd",
        "agent2": "/etc/gtm/doppler-token-agent2",
    }

    script = step["with"]["script"]
    uncommented = "\n".join(ln for ln in script.splitlines() if not ln.lstrip().startswith("#"))
    assert "sudo -n /usr/local/sbin/gtm-install-systemd" in uncommented
    assert "docker builder prune -f --filter until=72h" in uncommented
    assert "docker image prune -f --filter until=168h" in uncommented
    assert "/etc/environment" not in uncommented


def _init_git_systemd_repo(repo_dir: Path) -> Path:
    repo_dir = repo_dir.resolve()
    systemd_dir = repo_dir / "systemd"
    systemd_dir.mkdir(parents=True)
    (systemd_dir / "gtm-backup-nightly.service").write_text(
        "[Unit]\nDescription=test\n[Service]\nExecStart=doppler run -- /opt/gtm-engine/systemd/backup-nightly.sh all\n",
        encoding="utf-8",
    )
    (systemd_dir / "gtm-backup-nightly.timer").write_text(
        "[Timer]\nOnCalendar=daily\n", encoding="utf-8"
    )
    git = ["git", "-c", "user.email=test@example.com", "-c", "user.name=test"]
    subprocess.run([*git, "init", "-q"], cwd=repo_dir, check=True)
    subprocess.run([*git, "add", "."], cwd=repo_dir, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "init"], cwd=repo_dir, check=True)
    subprocess.run(
        [*git, "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=repo_dir, check=True
    )
    return systemd_dir


def test_gtm_install_systemd_syncs_clean_units_and_rejects_traversal_symlinks_and_dirty_tree(
    tmp_path: Path,
) -> None:
    tmp_path = tmp_path.resolve()
    if not INSTALL_WRAPPER.is_file():
        pytest.skip("deploy/gtm-install-systemd not present in OSS carve")
    assert os.access(INSTALL_WRAPPER, os.X_OK), (
        "deploy/gtm-install-systemd must be executable (0755)"
    )

    # Verify canonical unit allowlist in deploy/gtm-install-systemd covers 100% of repo systemd/gtm-*.{service,timer}
    wrapper_src = INSTALL_WRAPPER.read_text(encoding="utf-8")
    repo_units = sorted(
        p.name for p in (REPO / "systemd").glob("gtm-*.*") if p.suffix in {".service", ".timer"}
    )
    assert repo_units, "expected repo systemd/gtm-*.{service,timer} units"
    for unit_name in repo_units:
        stem = unit_name.rsplit(".", 1)[0]
        assert f'"{stem}"' in wrapper_src, (
            f"Repo unit {unit_name} missing from ALLOWED_STEMS in deploy/gtm-install-systemd"
        )

    repo_dir = tmp_path / "repo"
    dest_dir = tmp_path / "etc-systemd"
    dest_dir.mkdir()
    systemd_dir = _init_git_systemd_repo(repo_dir)

    base_env = {
        **os.environ,
        "GTM_INSTALL_SYSTEMD_REPO_DIR": str(repo_dir),
        "GTM_INSTALL_SYSTEMD_DEST_DIR": str(dest_dir),
        "GTM_INSTALL_SYSTEMD_TEST_MODE": "1",
    }
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        base_env.pop(k, None)

    # Positive control: clean git repo at origin/main with gtm-*.{service,timer} installs cleanly
    ok = subprocess.run([str(INSTALL_WRAPPER)], env=base_env, capture_output=True, text=True)
    assert ok.returncode == 0, f"{ok.stdout}\n{ok.stderr}"
    assert (dest_dir / "gtm-backup-nightly.service").is_file()
    assert (dest_dir / "gtm-backup-nightly.timer").is_file()

    # Rejects positional arguments
    bad_arg = subprocess.run(
        [str(INSTALL_WRAPPER), "--enable"], env=base_env, capture_output=True, text=True
    )
    assert bad_arg.returncode == 2

    # Rejects traversal in path
    trav = subprocess.run(
        [str(INSTALL_WRAPPER)],
        env={**base_env, "GTM_INSTALL_SYSTEMD_REPO_DIR": f"{repo_dir}/../repo"},
        capture_output=True,
        text=True,
    )
    assert trav.returncode != 0
    assert "traversal" in trav.stderr

    # RT-02 Attack 3: Rejects parent symlink along REPO_DIR path
    sym_parent = tmp_path / "sym-parent"
    sym_parent.symlink_to(tmp_path)
    sym_parent_res = subprocess.run(
        [str(INSTALL_WRAPPER)],
        env={**base_env, "GTM_INSTALL_SYSTEMD_REPO_DIR": str(sym_parent / "repo")},
        capture_output=True,
        text=True,
    )
    assert sym_parent_res.returncode != 0
    assert "symlink" in sym_parent_res.stderr

    # Rejects untracked / modified unit file in systemd/
    (systemd_dir / "gtm-rogue.service").write_text("[Unit]\n", encoding="utf-8")
    dirty = subprocess.run([str(INSTALL_WRAPPER)], env=base_env, capture_output=True, text=True)
    assert dirty.returncode != 0
    assert "dirty systemd/" in dirty.stderr
    (systemd_dir / "gtm-rogue.service").unlink()

    git = ["git", "-c", "user.email=test@example.com", "-c", "user.name=test"]

    # RT-02 Attack 1: core.fsmonitor in .git/config is refused AND never executed
    marker = tmp_path / "fsmonitor_pwned"
    payload = tmp_path / "payload.sh"
    payload.write_text(f"#!/bin/sh\necho PWNED > {marker}\nexit 0\n", encoding="utf-8")
    payload.chmod(0o755)
    subprocess.run([*git, "config", "core.fsmonitor", str(payload)], cwd=repo_dir, check=True)
    fsm_res = subprocess.run([str(INSTALL_WRAPPER)], env=base_env, capture_output=True, text=True)
    assert fsm_res.returncode != 0
    assert not marker.exists(), "core.fsmonitor payload executed!"
    subprocess.run([*git, "config", "--unset", "core.fsmonitor"], cwd=repo_dir, check=True)

    # RT-02 Attack 2a: local commit ahead of refs/remotes/origin/main is refused
    (systemd_dir / "gtm-backup.service").write_text("[Unit]\nDescription=local\n", encoding="utf-8")
    subprocess.run([*git, "add", "systemd/gtm-backup.service"], cwd=repo_dir, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "local unpushed"], cwd=repo_dir, check=True)
    local_commit = subprocess.run(
        [str(INSTALL_WRAPPER)], env=base_env, capture_output=True, text=True
    )
    assert local_commit.returncode != 0
    assert "origin/main" in local_commit.stderr
    assert not (dest_dir / "gtm-backup.service").exists()

    # RT-02 Attack 2b: unlisted gtm-root-shell.service refused even when matching origin/main
    (systemd_dir / "gtm-root-shell.service").write_text("[Unit]\n", encoding="utf-8")
    subprocess.run([*git, "add", "systemd/gtm-root-shell.service"], cwd=repo_dir, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "unlisted gtm unit"], cwd=repo_dir, check=True)
    subprocess.run(
        [*git, "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=repo_dir, check=True
    )
    unlisted = subprocess.run([str(INSTALL_WRAPPER)], env=base_env, capture_output=True, text=True)
    assert unlisted.returncode != 0
    assert "allowlist" in unlisted.stderr
    subprocess.run([*git, "rm", "-q", "systemd/gtm-root-shell.service"], cwd=repo_dir, check=True)

    # Rejects committed non-gtm unit filename (e.g. sshd.service)
    (systemd_dir / "sshd.service").write_text("[Unit]\n", encoding="utf-8")
    subprocess.run([*git, "add", "systemd/sshd.service"], cwd=repo_dir, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "bad unit"], cwd=repo_dir, check=True)
    subprocess.run(
        [*git, "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=repo_dir, check=True
    )
    bad_name = subprocess.run([str(INSTALL_WRAPPER)], env=base_env, capture_output=True, text=True)
    assert bad_name.returncode != 0
    assert "invalid systemd unit filename" in bad_name.stderr

    # Rejects committed symlink inside systemd/
    subprocess.run([*git, "rm", "-q", "systemd/sshd.service"], cwd=repo_dir, check=True)
    (systemd_dir / "gtm-backup.timer").symlink_to("/etc/passwd")
    subprocess.run([*git, "add", "systemd/gtm-backup.timer"], cwd=repo_dir, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "symlink unit"], cwd=repo_dir, check=True)
    subprocess.run(
        [*git, "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=repo_dir, check=True
    )
    sym = subprocess.run([str(INSTALL_WRAPPER)], env=base_env, capture_output=True, text=True)
    assert sym.returncode != 0
    assert "symlink" in sym.stderr


def test_gtm_install_systemd_real_repo_units_and_filter_symlink_directive_guards(
    tmp_path: Path,
) -> None:
    """F-03: real systemd/ units install cleanly; clean filters, symlinked .git/config, and rogue directives are refused."""
    tmp_path = tmp_path.resolve()
    if not INSTALL_WRAPPER.is_file():
        pytest.skip("deploy/gtm-install-systemd not present in OSS carve")

    repo_dir = tmp_path / "real-repo"
    shutil.copytree(
        REPO / "systemd",
        repo_dir / "systemd",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    dest_dir = tmp_path / "dest"
    dest_dir.mkdir()
    git = ["git", "-c", "user.email=test@example.com", "-c", "user.name=test"]
    subprocess.run([*git, "init", "-q"], cwd=repo_dir, check=True)
    subprocess.run([*git, "add", "."], cwd=repo_dir, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "real units"], cwd=repo_dir, check=True)
    subprocess.run(
        [*git, "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=repo_dir, check=True
    )
    base_env = {
        **os.environ,
        "GTM_INSTALL_SYSTEMD_REPO_DIR": str(repo_dir),
        "GTM_INSTALL_SYSTEMD_DEST_DIR": str(dest_dir),
        "GTM_INSTALL_SYSTEMD_TEST_MODE": "1",
    }
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        base_env.pop(k, None)

    ok = subprocess.run([str(INSTALL_WRAPPER)], env=base_env, capture_output=True, text=True)
    assert ok.returncode == 0, f"{ok.stdout}\n{ok.stderr}"

    # 1. [filter "pwn"] clean = ... is refused and never executed
    marker = tmp_path / "filter_pwned"
    with (repo_dir / ".git" / "config").open("a", encoding="utf-8") as fh:
        fh.write(f'\n[filter "pwn"]\n\tclean = touch {marker}\n')
    flt = subprocess.run([str(INSTALL_WRAPPER)], env=base_env, capture_output=True, text=True)
    assert flt.returncode != 0
    assert not marker.exists()

    # 2. Rogue ExecStart=/tmp/... or Environment=LD_PRELOAD=... is refused even when matching origin/main
    small_repo = tmp_path / "small-repo"
    small_sys = _init_git_systemd_repo(small_repo)
    small_env = {**base_env, "GTM_INSTALL_SYSTEMD_REPO_DIR": str(small_repo)}
    for bad_line, expected_err in (
        ("Environment=LD_PRELOAD=/tmp/evil.so", "forbidden Environment"),
        ("ExecStart=/tmp/evil.sh", "forbidden Exec binary"),
    ):
        (small_sys / "gtm-backup-nightly.service").write_text(
            f"[Unit]\nDescription=bad\n[Service]\n{bad_line}\n", encoding="utf-8"
        )
        subprocess.run([*git, "add", "."], cwd=small_repo, check=True)
        subprocess.run([*git, "commit", "-q", "-m", "bad directive"], cwd=small_repo, check=True)
        subprocess.run(
            [*git, "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=small_repo, check=True
        )
        bad_res = subprocess.run(
            [str(INSTALL_WRAPPER)], env=small_env, capture_output=True, text=True
        )
        assert bad_res.returncode != 0
        assert expected_err in bad_res.stderr

    # 3. Symlinked .git/config is refused
    cfg_path = small_repo / ".git" / "config"
    moved_cfg = tmp_path / "moved-git-config"
    cfg_path.rename(moved_cfg)
    cfg_path.symlink_to(moved_cfg)
    sym_cfg = subprocess.run([str(INSTALL_WRAPPER)], env=small_env, capture_output=True, text=True)
    assert sym_cfg.returncode != 0
    assert "symlink" in sym_cfg.stderr


def test_check_host_baseline_requires_no_root_login_under_prod_and_explicit_flag(
    tmp_path: Path,
) -> None:
    if not BASELINE_SCRIPT.is_file():
        pytest.skip("deploy/check-host-baseline.sh not present in OSS carve")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("bash", "awk"):
        real = shutil.which(tool)
        assert real
        (bin_dir / tool).symlink_to(real)
    (bin_dir / "ufw").write_text("#!/bin/sh\nprintf 'Status: active\\n'\n", encoding="utf-8")
    (bin_dir / "ufw").chmod(0o755)

    (bin_dir / "sshd").write_text(
        "#!/bin/sh\nprintf 'permitrootlogin prohibit-password\\npasswordauthentication no\\npubkeyauthentication yes\\n'\n",
        encoding="utf-8",
    )
    (bin_dir / "sshd").chmod(0o755)

    for flag in (["--require-no-root-login"], ["--role", "prod"]):
        res = subprocess.run(
            [str(BASELINE_SCRIPT), *flag],
            capture_output=True,
            text=True,
            env={"PATH": str(bin_dir)},
        )
        assert res.returncode != 0
        assert "permitrootlogin" in res.stderr

    (bin_dir / "sshd").write_text(
        "#!/bin/sh\nprintf 'permitrootlogin no\\npasswordauthentication no\\npubkeyauthentication yes\\n'\n",
        encoding="utf-8",
    )
    (bin_dir / "sshd").chmod(0o755)
    ok = subprocess.run(
        [str(BASELINE_SCRIPT), "--require-no-root-login"],
        capture_output=True,
        text=True,
        env={"PATH": str(bin_dir)},
    )
    assert ok.returncode == 0, f"{ok.stdout}\n{ok.stderr}"
