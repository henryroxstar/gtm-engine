"""Unit tests for the Syften worker MCP (``agent.mcp.syften``) — the deterministic
match-aggregation helpers (``_verdict``, ``_parse_analysis``, ``_summarize``, ``_sample``).

Real ``items/get`` records carry the AI verdict at ``item.analysis``, and — verified
2026-09-14 over 10,232 raw matches in ``content/<profile>/community-signals/raw/pull-*.json``
— it is often a Python-repr STRING rather than a JSON object, e.g.
``"{'nsfw': False, 'accept': False, 'rejection_reason': '...'}"``. A prior version of
``_verdict`` read only a top-level ``analysis`` field (absent from those records) and so
returned "unscored" for everything — its own docstring claimed the field was absent
entirely, which was itself wrong. These tests pin the fix: parse ``item.analysis`` safely
(``ast.literal_eval``, never ``eval``), tolerating the dict form, the repr-string form, a
missing form, and a malformed string (degrade to unscored, never raise).
"""

from __future__ import annotations

import pytest

pytest.importorskip("mcp", reason="mcp (FastMCP) not installed")

from agent.mcp.syften import server, tenancy  # noqa: E402


def _match(item_analysis) -> dict:
    """A record shaped like the real Syften API response: no top-level ``analysis``,
    fictional post content only."""
    return {
        "id": "match-id",
        "matched_on": "2026-09-14T00:00:00Z",
        "filter": "widget filter",
        "item": {
            "backend": "dev.to",
            "type": "article",
            "text": "a fictional post about widgets",
            "title": "fictional title",
            "author": "fictional-author",
            "analysis": item_analysis,
        },
    }


def test_verdict_parses_repr_string_analysis() -> None:
    m = _match("{'nsfw': False, 'accept': False, 'rejection_reason': 'not about widgets'}")
    assert server._verdict(m) == "rejected"


def test_verdict_parses_dict_analysis() -> None:
    m = _match({"nsfw": False, "accept": True, "rejection_reason": ""})
    assert server._verdict(m) == "accepted"


def test_verdict_missing_analysis_is_unscored() -> None:
    m = _match(None)
    assert server._verdict(m) == "unscored"
    m.pop("item")
    assert server._verdict(m) == "unscored"


def test_verdict_malformed_analysis_string_is_unscored_never_raises() -> None:
    m = _match("{'accept': True, unterminated")
    assert server._verdict(m) == "unscored"


def test_verdict_falls_back_to_top_level_analysis() -> None:
    m = {"filter": "f", "item": {"backend": "reddit"}, "analysis": {"accept": False}}
    assert server._verdict(m) == "rejected"


def test_parse_analysis_never_uses_the_unsafe_builtin() -> None:
    # ast.literal_eval only evaluates literal containers/values — it must refuse to run
    # arbitrary code smuggled into a match body.
    assert server._parse_analysis("__import__('os').system('echo pwned')") is None
    assert server._parse_analysis("not a dict at all") is None
    assert server._parse_analysis(42) is None
    assert server._parse_analysis({"accept": True}) == {"accept": True}


def test_summarize_computes_real_tallies_from_item_analysis() -> None:
    # Before the fix this scored 0 accepted/rejected regardless of the true split, because
    # _verdict only ever saw the (always-absent) top-level `analysis` field.
    matches = [
        _match({"accept": False}),
        _match({"accept": False}),
        _match({"accept": False}),
        _match({"accept": True}),
        _match("{'accept': True}"),
    ]
    summary = server._summarize(matches)
    bucket = summary["per_filter"]["widget filter"]
    assert bucket == {"accepted": 2, "rejected": 3, "unscored": 0, "total": 5}


def test_sample_reads_item_analysis() -> None:
    matches = [_match({"accept": False, "excerpt": "fictional excerpt"})]
    sample = server._sample(matches)
    assert sample[0]["accept"] is False
    assert sample[0]["excerpt"] == "fictional excerpt"


def test_sample_tolerates_repr_string_analysis() -> None:
    matches = [_match("{'accept': True, 'excerpt': 'fictional excerpt 2'}")]
    sample = server._sample(matches)
    assert sample[0]["accept"] is True
    assert sample[0]["excerpt"] == "fictional excerpt 2"


def test_raw_dir_falls_back_to_resolved_content_root(monkeypatch, tmp_path):
    monkeypatch.delenv("GTM_CONTENT_ROOT", raising=False)
    monkeypatch.setenv("GTM_PROFILE", "demo")
    monkeypatch.setattr(server, "resolve_content_root", lambda: tmp_path)
    assert server._raw_dir() == tmp_path / "demo" / "community-signals" / "raw"


def test_raw_dir_honours_content_root_override(monkeypatch, tmp_path):
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path))
    monkeypatch.setenv("GTM_PROFILE", "demo")
    assert server._raw_dir() == tmp_path.resolve() / "demo" / "community-signals" / "raw"


@pytest.mark.parametrize("profile", ["", "../x", "a/b", ".."])
def test_raw_dir_refuses_missing_or_unsafe_profile(monkeypatch, tmp_path, profile):
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(tmp_path))
    monkeypatch.setenv("GTM_PROFILE", profile)
    monkeypatch.setattr(tenancy, "read_active_marker", lambda: None)  # no desktop fallback
    assert server._raw_dir() is None


# --- per-tenant partition at write time ------------------------------------------- #
# The Syften account is shared across tenants. A pull returns every tenant's matches, so
# the raw file must hold ONLY the rows this tenant's syften-filters.json owns (strict),
# and the returned tallies must not name another tenant's filter strings.

_OWNED = "widget lang:en $tag:demo-widget"
_FOREIGN = "gadget lang:en $tag:other-gadget"


def _tagged(flt: str, n: int = 0) -> dict:
    m = _match({"accept": True})
    m["id"] = f"match-{flt[:6]}-{n}"
    m["filter"] = flt
    return m


def _write_partition(profiles_root, profile: str, body) -> None:
    d = profiles_root / profile / "knowledge"
    d.mkdir(parents=True, exist_ok=True)
    text = body if isinstance(body, str) else __import__("json").dumps(body)
    (d / "syften-filters.json").write_text(text, encoding="utf-8")


def _strict(*filters: str) -> dict:
    return {
        "strict": True,
        "filters": {f: {"entity": "Fictional", "category": "test"} for f in filters},
    }


def test_partition_strict_keeps_only_owned_rows(monkeypatch, tmp_path):
    monkeypatch.setenv("GTM_PROFILES_ROOT", str(tmp_path))
    _write_partition(tmp_path, "demo", _strict(_OWNED))
    rows = [_tagged(_OWNED, 1), _tagged(_FOREIGN, 2), _tagged(_OWNED, 3)]
    kept, dropped, status = tenancy.partition(rows, "demo")
    assert [r["filter"] for r in kept] == [_OWNED, _OWNED]
    assert dropped == 1
    assert status == "enforced"


@pytest.mark.parametrize(
    "body",
    [
        {"strict": False, "filters": {_OWNED: {"entity": "F", "category": "t"}}},
        None,  # no partition file at all
    ],
)
def test_partition_absent_or_non_strict_keeps_all_and_says_unenforced(monkeypatch, tmp_path, body):
    monkeypatch.setenv("GTM_PROFILES_ROOT", str(tmp_path))
    if body is not None:
        _write_partition(tmp_path, "demo", body)
    rows = [_tagged(_OWNED), _tagged(_FOREIGN)]
    kept, dropped, status = tenancy.partition(rows, "demo")
    assert kept == rows
    assert dropped == 0
    assert status == "unenforced"


def test_partition_unreadable_file_fails_closed(monkeypatch, tmp_path):
    """A partition file that exists but cannot be parsed must not fall open: ownership is
    unknown, so nothing is persisted for this tenant."""
    monkeypatch.setenv("GTM_PROFILES_ROOT", str(tmp_path))
    _write_partition(tmp_path, "demo", "{not json")
    rows = [_tagged(_OWNED), _tagged(_FOREIGN)]
    kept, dropped, status = tenancy.partition(rows, "demo")
    assert kept == []
    assert dropped == 2
    assert status == "unreadable"


def test_active_profile_falls_back_to_desktop_marker(monkeypatch):
    monkeypatch.delenv("GTM_PROFILE", raising=False)
    monkeypatch.setattr(tenancy, "read_active_marker", lambda: "demo")
    assert tenancy.active_profile() == "demo"


def test_active_profile_env_wins_over_marker(monkeypatch):
    monkeypatch.setenv("GTM_PROFILE", "demo")
    monkeypatch.setattr(tenancy, "read_active_marker", lambda: "other")
    assert tenancy.active_profile() == "demo"


@pytest.mark.parametrize("marker", ["../x", "a/b", "..", None])
def test_active_profile_refuses_unsafe_or_missing_marker(monkeypatch, marker):
    monkeypatch.delenv("GTM_PROFILE", raising=False)
    monkeypatch.setattr(tenancy, "read_active_marker", lambda: marker)
    assert tenancy.active_profile() is None


def test_get_matches_persists_and_reports_only_owned_rows(monkeypatch, tmp_path):
    import asyncio
    import json

    content, profiles = tmp_path / "content", tmp_path / "profiles"
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(content))
    monkeypatch.setenv("GTM_PROFILES_ROOT", str(profiles))
    monkeypatch.setenv("GTM_PROFILE", "demo")
    monkeypatch.setattr(server, "resolve_content_root", lambda: content)
    monkeypatch.setattr(server, "_PAGE_PAUSE_S", 0)
    _write_partition(profiles, "demo", _strict(_OWNED))
    page = [_tagged(_OWNED, 1), _tagged(_FOREIGN, 2), _tagged(_FOREIGN, 3)]
    for m in page:
        m["matched_on"] = "2999-01-01T00:00:00Z"  # inside any window

    async def fake_post(path, body):
        return page

    monkeypatch.setattr(server, "_post", fake_post)
    result = json.loads(asyncio.run(server.syften_get_matches(timeframe="7d")))

    assert result["tenant_partition"] == "enforced"
    assert result["dropped_off_tenant"] == 2
    assert result["fetched"] == 3
    assert result["kept"] == 1
    assert list(result["per_filter"]) == [_OWNED]  # no foreign filter string leaks back
    persisted = json.loads(open(result["raw_path"], encoding="utf-8").read())
    assert [m["filter"] for m in persisted] == [_OWNED]
    assert result["raw_path"].startswith(str(content / "demo"))
