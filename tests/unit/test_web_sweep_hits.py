import pytest

from gtm_core.web_sweep_hits import _determine_agent_kind, get_ai_vocab_regex


def test_dynamic_regex_compilation(tmp_path, monkeypatch):
    profile = "test_profile"

    # Setup mock knowledge dir
    knowledge_dir = tmp_path / "profiles" / profile / "knowledge"
    knowledge_dir.mkdir(parents=True)

    web_sweep_toml = knowledge_dir / "web-sweep.toml"
    web_sweep_toml.write_text("""
ai_vocabulary = ["agentic finance", "x402", "third-party agents"]
""")

    role_vocab_toml = knowledge_dir / "role-vocabulary.toml"
    role_vocab_toml.write_text("""
[[persona]]
name = "ai-platform"
cues = ["VP of GenAI"]
""")

    # Mock resolve_knowledge_file
    def mock_resolve(profiles_root, p, filename, **kwargs):
        return knowledge_dir / filename

    import gtm_core.web_sweep_hits as module

    monkeypatch.setattr(module, "resolve_knowledge_file", mock_resolve)

    # Test _determine_agent_kind
    # "agentic finance" is in web-sweep.toml
    assert (
        _determine_agent_kind("We are building agentic finance solutions.", profile=profile) == "ai"
    )

    # "VP of GenAI" is in role-vocabulary.toml
    assert _determine_agent_kind("New VP of GenAI joins the team.", profile=profile) == "ai"

    # Backward compatibility tests
    assert _determine_agent_kind("Some third-party agents.", profile=profile) == "ai"
    assert _determine_agent_kind("Using x402 processor.", profile=profile) == "ai"


def _knowledge(tmp_path, monkeypatch, files: dict[str, str]):
    """A profile whose knowledge folder holds exactly ``files`` (name -> text), no more."""
    import gtm_core.web_sweep_hits as module

    knowledge_dir = tmp_path / "profiles" / "test_profile" / "knowledge"
    knowledge_dir.mkdir(parents=True)
    for name, text in files.items():
        (knowledge_dir / name).write_text(text)
    monkeypatch.setattr(
        module, "resolve_knowledge_file", lambda root, p, filename, **kw: knowledge_dir / filename
    )
    module._regex_cache.clear()
    return "test_profile"


# Issue #1079: both files are optional. `web-sweep.toml` is documented as optional and the query
# step falls back without it; onboarding deliberately never writes `role-vocabulary.toml`. A
# missing file used to raise mid-run, after the run had already spent money. Now an absent file
# contributes no terms: classification still runs (human / unclear / none), but nothing is
# called "ai" — which grants strength H — on the strength of a file nobody wrote.


def test_neither_file_classifies_without_granting_ai(tmp_path, monkeypatch, capsys):
    profile = _knowledge(tmp_path, monkeypatch, {})

    assert _determine_agent_kind("Agentic AI agents everywhere.", profile=profile) == "unclear"
    assert _determine_agent_kind("Our insurance agents are local.", profile=profile) == "human"
    assert _determine_agent_kind("Quarterly results were flat.", profile=profile) == "none"
    assert "web-sweep.toml" in capsys.readouterr().err


def test_missing_role_vocabulary_keeps_the_web_sweep_terms(tmp_path, monkeypatch):
    profile = _knowledge(tmp_path, monkeypatch, {"web-sweep.toml": 'ai_vocabulary = ["x402"]'})

    assert _determine_agent_kind("Using x402 processor.", profile=profile) == "ai"
    assert _determine_agent_kind("Hired a head of ai platform agent.", profile=profile) != "ai"


def test_queries_only_web_sweep_does_not_raise(tmp_path, monkeypatch):
    # A file with only [queries] is valid to profile_readiness_checks and to the query step.
    profile = _knowledge(tmp_path, monkeypatch, {"web-sweep.toml": "[queries]\nnewsroom = '...'"})

    assert _determine_agent_kind("Agentic AI agents everywhere.", profile=profile) == "unclear"


def test_malformed_ai_vocabulary_still_fails_loudly(tmp_path, monkeypatch):
    # A file that EXISTS but is wrong still raises: that is an authoring error, not an absence.
    profile = _knowledge(tmp_path, monkeypatch, {"web-sweep.toml": 'ai_vocabulary = "ai"'})

    with pytest.raises(ValueError):
        _determine_agent_kind("Test text", profile=profile)


def test_empty_vocabulary_matches_nothing(tmp_path, monkeypatch):
    # An empty alternation compiles to a pattern that matches EVERY string, which would label
    # every hit "ai". No terms must mean no matches.
    role = '[[persona]]\nname = "budget-holder"\ncues = ["head of"]\n'
    profile = _knowledge(
        tmp_path,
        monkeypatch,
        {"web-sweep.toml": "ai_vocabulary = []", "role-vocabulary.toml": role},
    )

    assert not get_ai_vocab_regex(profile).search("anything at all")
    assert _determine_agent_kind("Our insurance agents are local.", profile=profile) == "human"


def test_role_cues_are_literal_text(tmp_path, monkeypatch):
    # Role cues are plain text (role_vocabulary matches them as substrings): the dots in
    # "chief a.i." are dots, and a cue that ends in punctuation still matches before a space.
    role = '[[persona]]\nname = "ai-platform"\ncues = ["chief a.i."]\n'
    profile = _knowledge(
        tmp_path,
        monkeypatch,
        {"web-sweep.toml": "ai_vocabulary = []", "role-vocabulary.toml": role},
    )
    regex = get_ai_vocab_regex(profile)

    assert regex.search("Meet our chief a.i. officer")
    assert not regex.search("Meet our chief axiz officer")


def test_word_terms_keep_their_exact_pattern(tmp_path, monkeypatch):
    # tests/regression/goldens/one_product_base.json pins this exact text; word-edged terms
    # must compile to the same `\bterm\b` alternation as before.
    role = '[[persona]]\nname = "ai-platform"\ncues = ["head of ai platform"]\n'
    profile = _knowledge(
        tmp_path,
        monkeypatch,
        {"web-sweep.toml": 'ai_vocabulary = ["relay", "mesh"]', "role-vocabulary.toml": role},
    )

    assert get_ai_vocab_regex(profile).pattern == r"\brelay\b|\bmesh\b|\bhead of ai platform\b"


def test_approval_gateway_validation():
    from gtm_core.gateways import ApprovalGateway

    assert ApprovalGateway.validate_regex_token("valid word") is True
    # *bad* is not a valid regex token because it starts with *
    with pytest.raises(ValueError):
        ApprovalGateway.validate_regex_token("*bad*")


def test_mtime_caching(tmp_path, monkeypatch):
    import time

    profile = "test_profile"

    knowledge_dir = tmp_path / "profiles" / profile / "knowledge"
    knowledge_dir.mkdir(parents=True)

    web_sweep_toml = knowledge_dir / "web-sweep.toml"
    web_sweep_toml.write_text('ai_vocabulary = ["term1"]')

    role_vocab_toml = knowledge_dir / "role-vocabulary.toml"
    role_vocab_toml.write_text("")

    def mock_resolve(profiles_root, p, filename, **kwargs):
        return knowledge_dir / filename

    import gtm_core.web_sweep_hits as module

    monkeypatch.setattr(module, "resolve_knowledge_file", mock_resolve)

    # First call, should compile and cache
    regex1 = get_ai_vocab_regex(profile)
    assert regex1.search("term1")
    assert not regex1.search("term2")

    # Sleep to ensure mtime changes
    time.sleep(0.01)

    # Modify web-sweep.toml
    web_sweep_toml.write_text('ai_vocabulary = ["term1", "term2"]')

    # Second call, mtime changed, should recompile
    regex2 = get_ai_vocab_regex(profile)
    assert regex2.search("term2")
    assert regex1 is not regex2
