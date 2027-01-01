"""Unit tests for D7 (PRD-081 GE-R3 verifier first / T4d): ledger verifier excuses recorded redactions.

The excuse is narrow by construction, and these tests are the proof. A recorded erasure buys exactly
one thing: the *named* PII keys of *one* pinned line of *one* named ledger of *one* named workspace may
change. Everything else on that line — ``prev_sha256``, ``event``, ``cost_usd``, ``decided_by``, the
whole rest of the row — is pinned by ``kept_sha256`` over the canonical projection of the original
row, so a recorded erasure is never a licence to rewrite the row around it.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from gtm_core.ledger_redaction import kept_projection_sha256, redacted_side_path
from gtm_core.ledger_verify import main, verify_chain
from gtm_core.ledgers import GENESIS_HASH, _line_sha256

WS = "11111111-1111-1111-1111-111111111111"
OTHER_WS = "22222222-2222-2222-2222-222222222222"


def _kept_sha(record: dict, redacted_keys: tuple[str, ...]) -> str:
    """The canonical kept-projection hash, computed independently of the verifier.

    Pins the canonical form the redaction writer (D8) must produce: the row minus the redacted keys
    and minus the two markers the writer adds, as compact sorted JSON.
    """
    dropped = {*redacted_keys, "redacted", "erasure_id"}
    kept = {k: v for k, v in record.items() if k not in dropped}
    blob = json.dumps(kept, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _write_chained_ledger(path: Path, records: list[dict]) -> list[str]:
    """Write a chained JSONL ledger and return the raw lines written."""
    raw_lines: list[str] = []
    prev_hash = GENESIS_HASH
    for rec in records:
        row = {"prev_sha256": prev_hash, **rec}
        raw = json.dumps(row, sort_keys=True)
        raw_lines.append(raw)
        prev_hash = _line_sha256(raw)
    path.write_text("\n".join(raw_lines) + "\n", encoding="utf-8")
    return raw_lines


_ROWS = [
    {"event": "optout_detected", "email": "first@acme.example", "snippet": "ok", "cost_usd": 0.0},
    {
        "event": "optout_detected",
        "email": "erase-me@acme.example",
        "snippet": "stop",
        "cost_usd": 0.0,
    },
    {"event": "dnc_add", "email": "third@acme.example", "snippet": "hello", "cost_usd": 0.25},
]


def _seed(tmp_path: Path, *, hosted: bool = False) -> tuple[Path, list[str]]:
    base = tmp_path / "data" / "workspaces" / WS if hosted else tmp_path
    ledger = base / "content" / "acme" / "history.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    return ledger, _write_chained_ledger(ledger, _ROWS)


def _erasure_log(
    tmp_path: Path,
    records: list[dict],
    *,
    name: str = "erasure-log.jsonl",
    workspace: str = WS,
) -> Path:
    """An erasure log OUTSIDE the content tree being verified (GE-R11), at its one home's shape.

    ``<root>/data/erasure/<workspace_id>/erasure-log.jsonl`` is what ``resolve_erasure_log`` produces,
    and the CLI accepts no other shape, so the fixture uses it too.
    """
    log = tmp_path / "data" / "erasure" / workspace / name
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return log


def _record(
    original: dict | None = None,
    *,
    erasure_id: str = "er-001",
    redacted_keys: tuple[str, ...] = ("email", "snippet"),
    **over,
) -> dict:
    """One erasure-log record: the independent witness, bound to workspace + ledger + line.

    The witness carries the two hashes as well as the binding, because they are what pins the row:
    a side file that is the only home for ``kept_sha256`` certifies itself (blocking 1). Passing no
    ``original`` builds the hash-less record, which is incomplete and witnesses nothing.
    """
    hashes = (
        {}
        if original is None
        else {
            "original_sha256": _line_sha256(json.dumps(original, sort_keys=True)),
            "kept_sha256": _kept_sha(original, redacted_keys),
        }
    )
    return {
        "erasure_id": erasure_id,
        "workspace_id": WS,
        "ledger": "acme/history.jsonl",
        "line": 2,
        **hashes,
        **over,
    }


def _entry(
    original: dict,
    *,
    line: int = 2,
    erasure_id: str = "er-001",
    redacted_keys: tuple[str, ...] = ("email", "snippet"),
    **over,
) -> dict:
    """One redaction sidecar entry for ``original`` (the row as it was before redaction)."""
    return {
        "line": line,
        "original_sha256": _line_sha256(json.dumps(original, sort_keys=True)),
        "erasure_id": erasure_id,
        "workspace_id": WS,
        "ledger": "acme/history.jsonl",
        "redacted_keys": list(redacted_keys),
        "kept_sha256": _kept_sha(original, redacted_keys),
        **over,
    }


def _sidecar(ledger: Path, entries: list[dict], *, name: str | None = None) -> Path:
    side = redacted_side_path(ledger) if name is None else ledger.with_name(name)
    side.write_text(json.dumps({"redactions": entries}), encoding="utf-8")
    return side


def _redact(
    original: dict, *, erasure_id: str = "er-001", keys=("email", "snippet"), **over
) -> dict:
    """The row as the redaction writer leaves it: named keys replaced, markers added."""
    out = dict(original)
    for key in keys:
        out[key] = "[REDACTED]"
    out["redacted"] = True
    out["erasure_id"] = erasure_id
    out.update(over)
    return out


def _rewrite(ledger: Path, raw_lines: list[str], line_no: int, record: dict) -> None:
    lines = list(raw_lines)
    lines[line_no - 1] = json.dumps(record, sort_keys=True)
    ledger.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _valid_redaction(tmp_path: Path, *, hosted: bool = False) -> tuple[Path, list[str], dict, Path]:
    """Seed a ledger whose line 2 is a correctly recorded redaction. Returns (ledger, raws, orig, log)."""
    ledger, raws = _seed(tmp_path, hosted=hosted)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original))
    _sidecar(ledger, [_entry(original)])
    return ledger, raws, original, _erasure_log(tmp_path, [_record(original)])


# --------------------------------------------------------------------------------------
# T4d (i) to (iv): the rows the test plan names.
# --------------------------------------------------------------------------------------


def test_t4d_i_valid_redacted_line_with_sidecar_and_erasure_log_passes(tmp_path: Path):
    """T4d(i): redacted line + side-file entry + fixed redacted shape + erasure log record -> ok."""
    ledger, _, _, log = _valid_redaction(tmp_path)
    res = verify_chain(ledger, erasure_log=log)
    assert res.ok is True, res.breaks
    assert res.redacted == [(2, "er-001")]


def test_t4d_ii_hand_edited_line_with_no_sidecar_reports_break(tmp_path: Path):
    """T4d(ii): hand-edited line with no side-file entry reports a break."""
    ledger, raws = _seed(tmp_path)
    edited = {**json.loads(raws[1]), "email": "[REDACTED]"}
    _rewrite(ledger, raws, 2, edited)
    res = verify_chain(ledger)
    assert res.ok is False
    assert any(n == 3 and "prev_sha256 mismatch" in r for n, r in res.breaks)


def test_t4d_iii_forged_sidecar_without_erasure_log_record_reports_break(tmp_path: Path):
    """T4d(iii): hand-edited line + forged side-file entry with no matching erasure record -> break."""
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original, erasure_id="forged-er-999"))
    _sidecar(ledger, [_entry(original, erasure_id="forged-er-999")])
    log = _erasure_log(tmp_path, [_record(original)])  # only er-001 is recorded
    res = verify_chain(ledger, erasure_log=log)
    assert res.ok is False
    assert any(n == 2 and "not recorded" in r for n, r in res.breaks)


def test_t4d_iii_valid_erasure_id_with_unredacted_pii_reports_break(tmp_path: Path):
    """T4d(iii), second half: a recorded erasure id does not excuse a line still holding the PII."""
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    still_pii = _redact(original, keys=("snippet",))
    still_pii["redacted"], still_pii["erasure_id"] = True, "er-001"
    _rewrite(ledger, raws, 2, still_pii)
    _sidecar(ledger, [_entry(original)])  # claims email+snippet were redacted
    res = verify_chain(ledger, erasure_log=_erasure_log(tmp_path, [_record(original)]))
    assert res.ok is False
    assert any(n == 2 and "fixed redacted value" in r for n, r in res.breaks)


def test_t4d_iv_sidecar_whose_stored_hash_breaks_neighbour_links_reports_break(tmp_path: Path):
    """T4d(iv): side-file entry whose stored hash does not make neighbouring links hold -> break."""
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original))
    _sidecar(ledger, [_entry(original, original_sha256="0" * 64)])
    res = verify_chain(ledger, erasure_log=_erasure_log(tmp_path, [_record(original)]))
    assert res.ok is False
    assert any(n == 3 and "prev_sha256 mismatch" in r for n, r in res.breaks)


# --------------------------------------------------------------------------------------
# Blocking 1: the excuse has an independent witness, and covers only the named keys.
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field,value",
    [("event", "dnc_add"), ("cost_usd", 99.0), ("stage", "publish"), ("prev_sha256", "0" * 64)],
)
def test_a_rewritten_field_outside_the_redacted_keys_still_breaks(tmp_path: Path, field, value):
    """An excused line may change its named PII keys and nothing else (blocking 1)."""
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original, **{field: value}))
    _sidecar(ledger, [_entry(original)])
    res = verify_chain(ledger, erasure_log=_erasure_log(tmp_path, [_record(original)]))
    assert res.ok is False
    assert any(n == 2 for n, _ in res.breaks), res.breaks


def test_a_whole_row_replaced_under_a_recorded_erasure_still_breaks(tmp_path: Path):
    """The row cannot be swapped for a different row that merely carries the markers."""
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    forged = {
        "prev_sha256": original["prev_sha256"],
        "event": "publish",
        "email": "[REDACTED]",
        "snippet": "[REDACTED]",
        "cost_usd": 0.0,
        "redacted": True,
        "erasure_id": "er-001",
    }
    _rewrite(ledger, raws, 2, forged)
    _sidecar(ledger, [_entry(original)])
    res = verify_chain(ledger, erasure_log=_erasure_log(tmp_path, [_record(original)]))
    assert res.ok is False
    assert any(n == 2 and "outside the recorded redacted keys" in r for n, r in res.breaks)


def test_deleting_a_pii_key_instead_of_redacting_it_still_breaks(tmp_path: Path):
    """Removing ``email`` outright is not the fixed redacted shape — it must be present and redacted."""
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    dropped = _redact(original)
    del dropped["email"]
    _rewrite(ledger, raws, 2, dropped)
    _sidecar(ledger, [_entry(original)])
    res = verify_chain(ledger, erasure_log=_erasure_log(tmp_path, [_record(original)]))
    assert res.ok is False
    assert any(n == 2 and "absent" in r for n, r in res.breaks)


def test_a_redaction_on_the_final_line_is_still_constrained(tmp_path: Path):
    """No neighbour link follows the last line, so ``kept_sha256`` is the only thing holding it."""
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[2])
    entry = _entry(original, line=3)
    record = _record(original, line=3)
    # A correct redaction of the final line is accepted...
    _rewrite(ledger, raws, 3, _redact(original))
    _sidecar(ledger, [entry])
    log = _erasure_log(tmp_path, [record])
    assert verify_chain(ledger, erasure_log=log).ok is True
    # ...and the same redaction with one non-PII field rewritten is not.
    _rewrite(ledger, raws, 3, _redact(original, cost_usd=99.0))
    res = verify_chain(ledger, erasure_log=log)
    assert res.ok is False
    assert any(n == 3 and "outside the recorded redacted keys" in r for n, r in res.breaks)


def test_one_erasure_id_does_not_excuse_a_second_row(tmp_path: Path):
    """The witness is per (workspace, ledger, line): one erasure never excuses the row next to it."""
    ledger, raws = _seed(tmp_path)
    second, third = json.loads(raws[1]), json.loads(raws[2])
    _rewrite(ledger, raws, 2, _redact(second))
    raws_now = ledger.read_text(encoding="utf-8").splitlines()
    raws_now[2] = json.dumps(_redact(third), sort_keys=True)
    ledger.write_text("\n".join(raws_now) + "\n", encoding="utf-8")
    _sidecar(ledger, [_entry(second), _entry(third, line=3)])
    res = verify_chain(ledger, erasure_log=_erasure_log(tmp_path, [_record(second)]))  # line 2 only
    assert res.ok is False
    assert any(n == 3 and "not recorded" in r for n, r in res.breaks)


def test_an_erasure_recorded_for_another_workspace_does_not_excuse(tmp_path: Path):
    """A genuine erasure recorded in another workspace's log is not a witness for this ledger.

    Nothing in the single-tenant ledger path names a workspace, so the log's own home
    (``<root>/<workspace_id>/erasure-log.jsonl``) is the anchor: the entry's ``workspace_id`` and the
    log handed to the verifier must be the same workspace's.
    """
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original))
    _sidecar(ledger, [_entry(original)])  # claims WS
    log = _erasure_log(
        tmp_path, [_record(original)], workspace=OTHER_WS
    )  # ...verified against OTHER_WS's
    res = verify_chain(ledger, erasure_log=log)
    assert res.ok is False
    assert any(n == 2 and "belongs to workspace" in r for n, r in res.breaks), res.breaks


def test_a_sidecar_claiming_another_workspace_is_refused_on_a_hosted_tree(tmp_path: Path):
    """On ``data/workspaces/<id>/content/...`` the workspace is derived from the path and must agree.

    The worst case: the entry, the records and the log's home all agree on OTHER_WS, so only the
    ledger's own path says otherwise — and that is enough to refuse.
    """
    ledger, raws = _seed(tmp_path, hosted=True)  # the ledger lives under WS
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original))
    _sidecar(ledger, [_entry(original, workspace_id=OTHER_WS)])
    log = _erasure_log(tmp_path, [_record(original, workspace_id=OTHER_WS)], workspace=OTHER_WS)
    res = verify_chain(ledger, erasure_log=log)
    assert res.ok is False
    assert any(n == 2 and f"not '{WS}'" in r for n, r in res.breaks), res.breaks


def test_an_erasure_recorded_for_another_ledger_does_not_excuse(tmp_path: Path):
    """A sidecar copied beside a different ledger loses its witness."""
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original))
    _sidecar(ledger, [_entry(original, ledger="acme/dispatch-intents.jsonl")])
    log = _erasure_log(tmp_path, [_record(original, ledger="acme/dispatch-intents.jsonl")])
    res = verify_chain(ledger, erasure_log=log)
    assert res.ok is False
    assert any(n == 2 and "ledger" in r for n, r in res.breaks), res.breaks


@pytest.mark.parametrize("name", ["costs.jsonl", "denials.jsonl"])
def test_a_redaction_sidecar_beside_a_non_redactable_ledger_is_refused(tmp_path: Path, name):
    """GE-R3 scopes redaction to ``history.jsonl`` and ``dispatch-intents.jsonl``; nothing else."""
    ledger = tmp_path / "content" / "acme" / name
    ledger.parent.mkdir(parents=True, exist_ok=True)
    raws = _write_chained_ledger(ledger, _ROWS)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original))
    _sidecar(ledger, [_entry(original, ledger=f"acme/{name}")])
    log = _erasure_log(tmp_path, [_record(original, ledger=f"acme/{name}")])
    res = verify_chain(ledger, erasure_log=log)
    assert res.ok is False
    assert any(n == 0 and "not permitted" in r for n, r in res.breaks), res.breaks


def test_redacted_keys_outside_the_pii_set_are_refused_by_the_sidecar_loader(tmp_path: Path):
    """``redacted_keys`` is a closed set: a sidecar cannot name ``cost_usd`` as "redacted"."""
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original, keys=("cost_usd",)))
    _sidecar(ledger, [_entry(original, redacted_keys=("cost_usd",))])
    res = verify_chain(ledger, erasure_log=_erasure_log(tmp_path, [_record(original)]))
    assert res.ok is False
    assert any(n == 0 and "unreadable" in r for n, r in res.breaks), res.breaks


def test_an_entry_with_no_redacted_keys_is_refused(tmp_path: Path):
    """An excuse that names no key erases nothing and may not move the chain link."""
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original, keys=()))
    _sidecar(ledger, [_entry(original, redacted_keys=())])
    res = verify_chain(ledger, erasure_log=_erasure_log(tmp_path, [_record(original)]))
    assert res.ok is False


def test_the_writer_helper_agrees_with_the_canonical_projection(tmp_path: Path):
    """One home for the kept projection: the writer (D8) calls the same function the verifier checks."""
    original = json.loads(_seed(tmp_path)[1][1])
    keys = ("email", "snippet")
    assert kept_projection_sha256(original, keys) == _kept_sha(original, keys)
    assert kept_projection_sha256(_redact(original), keys) == _kept_sha(original, keys)


# --------------------------------------------------------------------------------------
# Blocking 2: the trust anchor is passed in, confined, and never discovered from the env.
# --------------------------------------------------------------------------------------


def test_a_redaction_sidecar_with_no_erasure_log_given_is_refused(tmp_path: Path, monkeypatch):
    """No ambient discovery: with no log passed, nothing is excused — and no env var supplies one."""
    ledger, _, _, log = _valid_redaction(tmp_path)
    monkeypatch.setenv("GTM_ERASURE_LOG_PATH", str(log))
    res = verify_chain(ledger)
    assert res.ok is False
    assert any(n == 0 and "no erasure log" in r for n, r in res.breaks), res.breaks


def test_an_erasure_log_inside_the_verified_tree_is_refused(tmp_path: Path):
    """GE-R11 keeps the log outside the restore set; a log in the tree is not an independent witness."""
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original))
    _sidecar(ledger, [_entry(original)])
    inside = ledger.parent / "erasure-log.jsonl"
    inside.write_text(json.dumps(_record(original)) + "\n", encoding="utf-8")
    res = verify_chain(ledger, erasure_log=inside)
    assert res.ok is False
    assert any(n == 0 and "inside the tree" in r for n, r in res.breaks), res.breaks


def test_an_erasure_log_inside_the_hosted_workspace_tree_is_refused(tmp_path: Path):
    """The backup restores the whole workspace volume, so "outside content/" is not far enough."""
    ledger, raws = _seed(tmp_path, hosted=True)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original))
    _sidecar(ledger, [_entry(original)])
    inside = (
        tmp_path / "data" / "workspaces" / WS / "erasure-log.jsonl"
    )  # beside content/, not in it
    inside.write_text(json.dumps(_record(original)) + "\n", encoding="utf-8")
    res = verify_chain(ledger, erasure_log=inside)
    assert res.ok is False
    assert any(n == 0 and "inside the tree" in r for n, r in res.breaks), res.breaks


def test_a_missing_erasure_log_reports_a_break(tmp_path: Path):
    """A log that is not there excuses nothing, and says so."""
    ledger, _, _, log = _valid_redaction(tmp_path)
    log.unlink()
    res = verify_chain(ledger, erasure_log=log)
    assert res.ok is False
    assert any(n == 0 and "not found" in r for n, r in res.breaks), res.breaks


def test_an_unreadable_erasure_log_line_reports_a_break_not_a_quiet_pass(tmp_path: Path):
    """§R1: a malformed line in the witness log surfaces on the result, naming its number."""
    ledger, _, original, log = _valid_redaction(tmp_path)
    log.write_text(json.dumps(_record(original)) + "\n{not json\n", encoding="utf-8")
    res = verify_chain(ledger, erasure_log=log)
    assert res.ok is False
    assert any(n == 0 and "line 2" in r for n, r in res.breaks), res.breaks


def test_an_incomplete_erasure_record_reports_a_break(tmp_path: Path):
    """A record carrying an erasure id but no binding is not a witness, and is not ignored either."""
    ledger, _, _, log = _valid_redaction(tmp_path)
    log.write_text(json.dumps({"erasure_id": "er-001"}) + "\n", encoding="utf-8")
    res = verify_chain(ledger, erasure_log=log)
    assert res.ok is False
    assert any(n == 0 and "line 1" in r for n, r in res.breaks), res.breaks


# --------------------------------------------------------------------------------------
# Finding 3: an excuse is never silent.
# --------------------------------------------------------------------------------------


def test_the_cli_names_the_excused_rows(tmp_path: Path, capsys, monkeypatch):
    """The OK branch reports the excused rows exactly as it reports accepted gaps — never silent."""
    ledger, _, _, log = _valid_redaction(tmp_path)
    monkeypatch.setattr("gtm_core.ledger_verify.resolve_erasure_log", lambda _ws: log)
    assert main([str(ledger), "--workspace", WS]) == 0
    out = capsys.readouterr().out
    assert "1 redaction" in out
    assert "line 2" in out
    assert "er-001" in out


def test_the_ok_line_cannot_be_forged_by_an_attacker_chosen_erasure_id(
    tmp_path: Path, capsys, monkeypatch
):
    """Round 3 note: the OK line interpolated the unbounded, attacker-chosen ``erasure_id``, so a
    newline inside it forged a whole operator-facing report line. ``--json`` escapes it itself."""
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    eid = "er-001\n  line 1: nothing to see here" + "z" * 200
    _rewrite(ledger, raws, 2, _redact(original, erasure_id=eid))
    _sidecar(ledger, [_entry(original, erasure_id=eid)])
    log = _erasure_log(tmp_path, [_record(original, erasure_id=eid)])
    monkeypatch.setattr("gtm_core.ledger_verify.resolve_erasure_log", lambda _ws: log)
    assert main([str(ledger), "--workspace", WS]) == 0
    out = capsys.readouterr().out
    assert out.count("\n") == 1, out
    assert len(out) < 220, out


def test_the_cli_refuses_a_redaction_sidecar_with_no_workspace_given(tmp_path: Path, capsys):
    """``--workspace`` is the only way to name the witness, so omitting it excuses nothing."""
    ledger, _, _, _ = _valid_redaction(tmp_path)
    assert main([str(ledger)]) == 1
    assert "no erasure log" in capsys.readouterr().err


# --------------------------------------------------------------------------------------
# Blocking 2: the erasure log has one home, workspace-scoped, outside the restore set.
# --------------------------------------------------------------------------------------


def test_the_erasure_log_has_one_workspace_scoped_home_outside_the_restore_set():
    """GE-R11: one resolver, per workspace, never inside the trees a restore brings back."""
    from gtm_core.paths import resolve_erasure_log, resolve_workspaces_root

    log = resolve_erasure_log(WS)
    assert log.name == "erasure-log.jsonl"
    assert log.parent.name == WS
    workspaces = resolve_workspaces_root()
    assert workspaces not in log.parents and log != workspaces


@pytest.mark.parametrize("bad", ["../escape", "a/b", "", ".", "..", "_workspace", "$WS"])
def test_the_erasure_log_resolver_refuses_an_unsafe_workspace_segment(bad):
    """The workspace id is guarded as a bare segment — directory traversal is the tenant-boundary risk."""
    from gtm_core.paths import resolve_erasure_log

    with pytest.raises(ValueError):
        resolve_erasure_log(bad)


# --------------------------------------------------------------------------------------
# Blocking 1 (review round 2): the two hashes are pinned by the WITNESS, not by the side file.
# --------------------------------------------------------------------------------------


def test_a_rewritten_audit_field_with_a_recomputed_kept_hash_still_breaks(tmp_path: Path):
    """The forgery R11 asks about: what does this report if ``kept_sha256`` is simply wrong?

    The actor can write the ledger and the side file but not the erasure log. Line 2 already carries
    a legitimate erasure record, so they rewrite the row's ``cost_usd``, keep the TRUE
    ``original_sha256`` (readable from line 3's ``prev_sha256``), recompute ``kept_sha256`` over the
    rewritten row with the public helper, and keep the markers and the redacted keys. Every
    neighbour link still holds. Only an independent witness to the two hashes can refuse this.
    """
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    rewritten = _redact(original, cost_usd=99.0)
    _rewrite(ledger, raws, 2, rewritten)
    _sidecar(ledger, [_entry(original, kept_sha256=_kept_sha(rewritten, ("email", "snippet")))])
    res = verify_chain(ledger, erasure_log=_erasure_log(tmp_path, [_record(original)]))
    assert res.ok is False, "a recomputed kept hash excused a rewritten cost_usd"
    assert any(n == 2 for n, _ in res.breaks), res.breaks


def test_a_forged_log_record_beside_the_true_one_still_breaks(tmp_path: Path):
    """The same forgery with the log append-writable too: the true record is still there.

    An actor who can append to the witness records the forged hashes as a second row for the same
    ``(workspace_id, ledger, line)``. Two records for one line are a contradiction in the witness
    itself — the key does not include the ``erasure_id`` and disagreement is not required — and a
    contradicted witness excuses nothing. A log the actor can REWRITE whole is no witness at all,
    which is why ``GE-R11`` keeps it out of their reach.
    """
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    rewritten = _redact(original, cost_usd=99.0)
    forged_kept = _kept_sha(rewritten, ("email", "snippet"))
    _rewrite(ledger, raws, 2, rewritten)
    _sidecar(ledger, [_entry(original, kept_sha256=forged_kept)])
    true_record = _record(original)
    res = verify_chain(
        ledger,
        erasure_log=_erasure_log(
            tmp_path, [true_record, {**true_record, "kept_sha256": forged_kept}]
        ),
    )
    assert res.ok is False, "an appended contradicting log record excused the rewrite"
    assert any("a second record" in r for _, r in res.breaks), res.breaks


@pytest.mark.parametrize("line_no", [2, 3])
def test_a_second_log_record_with_a_FRESH_erasure_id_for_one_line_still_breaks(
    tmp_path: Path, line_no
):
    """Round 3 §R11: the append a forger would ACTUALLY make — a fresh ``erasure_id``.

    Keying the contradiction on the whole ``(erasure_id, workspace_id, ledger, line)`` left this
    wide open: a fresh id is a different key, so nothing conflicted and nothing was poisoned. The
    id costs the forger nothing, because it is dropped from the kept projection. So they rewrite
    ``cost_usd``, name the fresh id on the ledger line AND in the side file, recompute
    ``kept_sha256`` over the rewritten row, keep the TRUE ``original_sha256`` (readable from the
    next line's ``prev_sha256``), and append one record carrying both forged hashes. Every
    neighbour link holds; on the final line there is no neighbour link at all. A SECOND record for
    one line — whatever id it carries — is the contradiction.
    """
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[line_no - 1])
    rewritten = _redact(original, erasure_id="forged-er-999", cost_usd=99.0)
    forged_kept = _kept_sha(rewritten, ("email", "snippet"))
    _rewrite(ledger, raws, line_no, rewritten)
    _sidecar(
        ledger,
        [_entry(original, line=line_no, erasure_id="forged-er-999", kept_sha256=forged_kept)],
    )
    log = _erasure_log(
        tmp_path,
        [
            _record(original, line=line_no),  # the legitimate erasure of this line
            _record(
                original, line=line_no, erasure_id="forged-er-999", kept_sha256=forged_kept
            ),  # the append
        ],
    )
    res = verify_chain(ledger, erasure_log=log)
    assert res.ok is False, "a fresh-erasure_id append excused a rewritten cost_usd"
    assert any("a second record" in r for _, r in res.breaks), res.breaks


def test_a_byte_identical_second_log_record_for_one_line_still_breaks(tmp_path: Path):
    """Round 4: the contradiction never compares the two records — not even for equality.

    D8's plan row states that a second record for one ``(workspace_id, ledger, line)`` poisons it
    *even if it is byte-identical*, which is the whole reason the erasure job must append exactly
    once. Both other contradiction tests append a record that DIFFERS, so the obvious "fix" for a
    retried job — an equality carve-out in ``_load_erasure_records`` — would leave every one of them
    green and make that plan row quietly false. This is the test that fails instead.
    """
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original))
    _sidecar(ledger, [_entry(original)])
    record = _record(original)
    res = verify_chain(ledger, erasure_log=_erasure_log(tmp_path, [record, dict(record)]))
    assert res.ok is False, "a byte-identical second log record left the line excused"
    assert any("a second record" in r for _, r in res.breaks), res.breaks


def test_a_second_log_record_differing_only_outside_the_pins_still_breaks(tmp_path: Path):
    """The shape a RETRY actually produces: the same three pins under a fresh ``recorded_at``.

    :func:`gtm_core.ledger_redaction._erasure_record` keeps the binding and the three pins and
    discards every other receipt field, so two records a byte comparison calls different are the
    same record to this module. A carve-out keyed on bytes would let this one through while refusing
    the one above — which is why D8's note says that if a carve-out is ever added it must be keyed
    on the 3-tuple of pins, not on bytes.
    """
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original))
    _sidecar(ledger, [_entry(original)])
    record = _record(original, recorded_at="2026-11-14T09:00:00Z")
    retry = {**record, "recorded_at": "2026-11-14T09:04:11Z", "attempt": 2}
    res = verify_chain(ledger, erasure_log=_erasure_log(tmp_path, [record, retry]))
    assert res.ok is False, "a retried append differing only outside the pins left the line excused"
    assert any("a second record" in r for _, r in res.breaks), res.breaks


def test_a_sidecar_whose_hashes_disagree_with_the_witness_is_refused(tmp_path: Path):
    """The side file may restate the two hashes; it may not be the only place they live."""
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original))
    _sidecar(ledger, [_entry(original)])
    log = _erasure_log(tmp_path, [_record(original_sha256="0" * 64, kept_sha256="1" * 64)])
    res = verify_chain(ledger, erasure_log=log)
    assert res.ok is False
    assert any(n == 2 and "erasure log records" in r for n, r in res.breaks), res.breaks


def test_a_log_record_with_no_hashes_is_not_a_witness(tmp_path: Path):
    """A record naming only workspace, ledger and line cannot pin the row: it is incomplete."""
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original))
    _sidecar(ledger, [_entry(original)])
    res = verify_chain(ledger, erasure_log=_erasure_log(tmp_path, [_record()]))
    assert res.ok is False
    assert any(n == 0 and "incomplete erasure record" in r for n, r in res.breaks), res.breaks


# --------------------------------------------------------------------------------------
# Blocking 2 (review round 2): "is this a hosted workspace tree?" has one home.
# --------------------------------------------------------------------------------------


def _laptop(tmp_path: Path) -> tuple[Path, list[str]]:
    """A single-tenant checkout that merely LIVES in a folder called ``workspaces``.

    ``~/workspaces/<repo>/content/<profile>/`` is an ordinary laptop layout. ``<repo>`` is not a
    workspace id, and treating it as one refuses every legitimate redaction.
    """
    ledger = tmp_path / "workspaces" / "gtm-engine" / "content" / "acme" / "history.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    return ledger, _write_chained_ledger(ledger, _ROWS)


def test_a_checkout_inside_a_workspaces_folder_is_not_a_hosted_workspace(tmp_path: Path):
    """Trap (a): no UUID check made ``<repo>`` the workspace, refusing every real redaction."""
    ledger, raws = _laptop(tmp_path)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original))
    _sidecar(ledger, [_entry(original)])
    res = verify_chain(ledger, erasure_log=_erasure_log(tmp_path / "outside", [_record(original)]))
    assert res.ok is True, res.breaks
    assert res.redacted == [(2, "er-001")]


def test_a_checkouts_own_erasure_log_home_is_not_inside_the_verified_tree(tmp_path: Path):
    """Trap (a), second half: the canonical log home is ``<repo>/data/erasure/<ws>/``.

    Mistaking ``<repo>`` for a hosted workspace made the whole repo the "tree being verified", so
    the one place the resolver puts the log was refused as no witness at all.
    """
    ledger, raws = _laptop(tmp_path)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original))
    _sidecar(ledger, [_entry(original)])
    log = _erasure_log(tmp_path / "workspaces" / "gtm-engine", [_record(original)])
    res = verify_chain(ledger, erasure_log=log)
    assert res.ok is True, res.breaks


def test_a_hosted_tree_under_an_overridden_workspaces_root_still_binds_its_workspace(
    tmp_path: Path, monkeypatch
):
    """Trap (b): with ``GTM_WORKSPACES_ROOT`` set to a root not named ``workspaces``, the hosted
    workspace-path binding vanished, and the entry only had to match the log's own parent directory
    name -- which the same actor placed."""
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "tenants"))
    ledger = tmp_path / "tenants" / WS / "content" / "acme" / "history.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    raws = _write_chained_ledger(ledger, _ROWS)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original))
    _sidecar(ledger, [_entry(original, workspace_id=OTHER_WS)])
    log = _erasure_log(tmp_path, [_record(original, workspace_id=OTHER_WS)], workspace=OTHER_WS)
    res = verify_chain(ledger, erasure_log=log)
    assert res.ok is False, "the ledger's own workspace was never consulted"
    assert any(n == 2 and f"not '{WS}'" in r for n, r in res.breaks), res.breaks


def test_an_erasure_log_inside_an_overridden_workspaces_root_tree_is_refused(
    tmp_path: Path, monkeypatch
):
    """Trap (b), second half: the restore brings back the whole workspace volume, whatever it is
    called. A log beside ``content/`` there is inside the restore set (``GE-R11``)."""
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "tenants"))
    ledger = tmp_path / "tenants" / WS / "content" / "acme" / "history.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    raws = _write_chained_ledger(ledger, _ROWS)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original))
    _sidecar(ledger, [_entry(original)])
    inside = tmp_path / "tenants" / WS / "erasure-log.jsonl"
    inside.write_text(json.dumps(_record(original)) + "\n", encoding="utf-8")
    res = verify_chain(ledger, erasure_log=inside)
    assert res.ok is False
    assert any(n == 0 and "inside the tree" in r for n, r in res.breaks), res.breaks


# --------------------------------------------------------------------------------------
# Findings 5 and 6: one home for the log, enforced in code; a repeated line is a break.
# --------------------------------------------------------------------------------------


def test_two_sidecar_entries_for_one_line_are_a_break(tmp_path: Path):
    """R1: the loader kept the last of two entries for one line, silently. Every other malformed
    sidecar shape is a break; a duplicate is one too."""
    ledger, raws = _seed(tmp_path)
    original = json.loads(raws[1])
    _rewrite(ledger, raws, 2, _redact(original))
    _sidecar(ledger, [_entry(original, redacted_keys=("email",)), _entry(original)])
    res = verify_chain(ledger, erasure_log=_erasure_log(tmp_path, [_record(original)]))
    assert res.ok is False
    assert any(n == 0 and "unreadable" in r for n, r in res.breaks), res.breaks


def test_the_cli_resolves_the_log_from_a_workspace_id(tmp_path: Path, monkeypatch):
    """R13: "the log has one home" is the resolver's output, not a sentence in a docstring. The CLI
    takes a workspace id and resolves the path itself, so no caller chooses where the witness is."""
    ledger, _, _, log = _valid_redaction(tmp_path)
    asked: list[str] = []

    def one_home(workspace_id: str) -> Path:
        asked.append(workspace_id)
        return log

    monkeypatch.setattr("gtm_core.ledger_verify.resolve_erasure_log", one_home)
    assert main([str(ledger), "--workspace", WS]) == 0
    assert asked == [WS]


def test_the_cli_has_no_flag_that_names_an_erasure_log_path(tmp_path: Path, capsys):
    """Round 3 finding 3: ``--erasure-log`` compared the given path against a resolver seeded from
    that path's OWN prefix (``path.parents[3]``), so the comparison was a tautology — ANY
    ``<anywhere>/data/erasure/<segment>/erasure-log.jsonl`` was accepted as the witness, which the
    test here used to assert with an arbitrary ``tmp_path``. A trust anchor of this class is "never
    a skill argument, profile value, CLI flag, or brain output" (CLAUDE.md), so the flag is gone and
    ``--workspace`` is the only way in.
    """
    ledger, _, _, log = _valid_redaction(tmp_path)
    with pytest.raises(SystemExit) as exc:
        main([str(ledger), "--erasure-log", str(log)])
    assert exc.value.code == 2
    assert "erasure-log" in capsys.readouterr().err


def test_the_redactable_ledger_gate_lives_in_the_module_that_owns_the_rule(tmp_path: Path):
    """Round 3 finding 4: §R13. ``gtm_core.ledger_redaction`` says it owns the whole rule and lists
    "the ledger is one of ``REDACTABLE_LEDGER_NAMES``" as a condition — but the only enforcement was
    in ``ledger_verify._load_sidecars``, so a second caller of ``load_redacted``/``refusal`` would
    silently lose the §R2-critical "``costs.jsonl`` is never redactable" property.
    """
    from gtm_core.ledger_redaction import load_redacted

    ledger = tmp_path / "content" / "acme" / "costs.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    raws = _write_chained_ledger(ledger, _ROWS)
    _sidecar(ledger, [_entry(json.loads(raws[1]), ledger="acme/costs.jsonl")])
    with pytest.raises(ValueError, match="not permitted beside costs.jsonl"):
        load_redacted(ledger)


def test_the_cli_refuses_a_workspace_segment_that_is_unsafe(tmp_path: Path, capsys):
    """The segment goes through the same guard as every workspace-scoped path, and the CLI answers
    a usage error instead of reaching for a traversed path."""
    ledger, _, _, _ = _valid_redaction(tmp_path)
    assert main([str(ledger), "--workspace", "../escape"]) == 2
    assert "unsafe workspace_id" in capsys.readouterr().err


# --------------------------------------------------------------------------------------
# D8 (2026-11-15): a batch claim in dispatch-intents.jsonl names a LIST of recipients, so an erasure
# redacts one element. The other recipients stay readable (their duplicate-send guard) and pinned.

_CLAIMS = [
    {"kind": "claim", "batch_id": "b1", "scope": "saleshandy:seq-1", "recipients": ["a@x.example"]},
    {
        "kind": "claim",
        "batch_id": "b2",
        "scope": "saleshandy:seq-1",
        "recipients": ["keep@x.example", "erase-me@acme.example"],
    },
    {"kind": "outcome", "batch_id": "b2", "state": "dispatched"},
]


def _list_kept_sha(record: dict, erasure_id: str) -> str:
    """Independent of the verifier: the list kept, redacted elements as one canonical token."""
    kept = {k: v for k, v in record.items() if k not in {"redacted", "erasure_id"}}
    prefix = f"erased:{erasure_id}"
    kept["recipients"] = [
        "[REDACTED]" if v == prefix or v.startswith(prefix + ":") else v for v in kept["recipients"]
    ]
    blob = json.dumps(kept, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _list_redaction(tmp_path: Path, *, tamper: dict | None = None) -> tuple[Path, Path]:
    ledger = tmp_path / "content" / "acme" / "dispatch-intents.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    raws = _write_chained_ledger(ledger, _CLAIMS)
    original = json.loads(raws[1])
    redacted = dict(original, recipients=["keep@x.example", "erased:er-001:2"])
    redacted.update(redacted=True, erasure_id="er-001")
    kept = _list_kept_sha(redacted, "er-001")
    _rewrite(ledger, raws, 2, {**redacted, **(tamper or {})})
    common = {
        "original_sha256": _line_sha256(raws[1]),
        "kept_sha256": kept,
        "erasure_id": "er-001",
        "workspace_id": WS,
        "ledger": "acme/dispatch-intents.jsonl",
    }
    _sidecar(ledger, [{"line": 2, "redacted_keys": ["recipients"], **common}])
    return ledger, _erasure_log(tmp_path, [{"line": 2, **common}])


def test_d8_one_recipient_of_a_batch_claim_is_redacted_and_verifies(tmp_path: Path):
    ledger, log = _list_redaction(tmp_path)
    result = verify_chain(ledger, erasure_log=log)
    assert result.ok, result.breaks
    assert result.redacted == [(2, "er-001")]


def test_d8_another_recipient_rewritten_under_the_record_is_a_break(tmp_path: Path):
    ledger, log = _list_redaction(
        tmp_path, tamper={"recipients": ["other@x.example", "erased:er-001:2"]}
    )
    assert not verify_chain(ledger, erasure_log=log).ok


def test_d8_a_list_with_no_redacted_element_is_a_break(tmp_path: Path):
    ledger, log = _list_redaction(
        tmp_path, tamper={"recipients": ["keep@x.example", "erase-me@acme.example"]}
    )
    assert not verify_chain(ledger, erasure_log=log).ok


def test_d8_the_scalar_projection_is_unchanged_by_the_list_rule():
    """A scalar key is still dropped, so the original and the redacted row project alike."""
    original = {"event": "optout_detected", "email": "erase-me@acme.example", "prev_sha256": "x"}
    redacted = dict(original, email="[REDACTED]", redacted=True, erasure_id="er-001")
    assert kept_projection_sha256(original, ("email",)) == kept_projection_sha256(
        redacted, ("email",), "er-001"
    )
