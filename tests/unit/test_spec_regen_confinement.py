"""PI-R4.3 latent-bug proof: the local (non-workspace) ``Confinement`` spec_regen builds.

``Confinement`` requires ``cwd``; ``resolve_confinement``'s local branch omitted it, so every
local spec regeneration raised ``TypeError`` before it could confine a single path.
"""

from __future__ import annotations

from types import SimpleNamespace

from agent.spec_regen import resolve_confinement


def test_local_confinement_carries_a_cwd(tmp_path, monkeypatch):
    monkeypatch.delenv("GTM_WORKSPACE_ID", raising=False)
    monkeypatch.delenv("WORKSPACE_ID", raising=False)
    cfg = SimpleNamespace(
        content_root=tmp_path / "content",
        profiles_root=tmp_path / "profiles",
        repo_root=tmp_path,
    )
    confine = resolve_confinement(cfg, "acme")
    content_dir = (tmp_path / "content" / "acme").resolve()
    assert confine.cwd == content_dir
    assert confine.write_roots == (content_dir,)
    assert confine.workspace_id is None
    assert confine.profile_name == "acme"


def test_a_passed_confinement_is_returned_unchanged(tmp_path):
    from agent.path_confinement import Confinement

    given = Confinement(
        read_roots=(tmp_path,),
        write_roots=(tmp_path,),
        cwd=tmp_path,
        workspace_id="ws-1",
    )
    assert resolve_confinement(SimpleNamespace(), "acme", given) is given
