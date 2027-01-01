"""T52 (PRD-075 A1-R13.6, Cut 0b): every gate reads the opt-out ledgers through one loader.

``gtm_core.suppression.load_suppression_index(profile, content_root)`` returns company ∪ workspace on a
hosted (C1) workspace and refuses there rather than read the company ledger alone. A gate that read
``suppression_ledger(...)`` itself would miss every other company's opt-out. Static half: no module
outside the loader reads a ``suppression_ledger()`` path (planted control). Behaviour half: on C1 the
gate entry points exclude a person recorded under ``acme`` when run for ``beta``, and refuse when the
workspace ledger cannot be read. Fixtures are fictional.
"""

from __future__ import annotations

import ast
import csv
import os
from pathlib import Path

import pytest

from gtm_core import suppression
from gtm_core.paths import workspace_content_root
from gtm_core.prospect_paths import workspace_suppression_ledger
from gtm_core.suppression import Suppression, WorkspaceLedgerUnreadable, record_optouts

ROOT = Path(__file__).resolve().parents[2]
SCANNED = ("agent", "backend", "gtm_core", "mcp_server", "cockpit", "scripts")
LOADER = "gtm_core/suppression/"
#: Readers that are not gates, each with its reason. Adding one is a reviewed decision.
NOT_GATES = {
    # Reconciles this company's own dnc-optout rows against the provider's list; it gates nothing.
    "agent/dnc_sync.py",
    # Copy this company's ledger rows into the workspace's tenant_suppression table (operator tools); nothing
    # is sent or filtered from what they read.
    "scripts/admin_sync.py",
    "scripts/import_to_pg.py",
}

_LEDGER_FUNCS = {"suppression_ledger"}
_READ_FUNCS = {"load_index", "load", "_read_entries", "_scan", "DictReader", "reader"}
_READ_METHODS = {"open", "read_text", "read_bytes"}


def _name(f: ast.AST) -> str:
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def _aliases(tree: ast.AST) -> tuple[set[str], set[str]]:
    """The ledger-path function and the reader names, each with any import alias."""
    ledger_funcs = set(_LEDGER_FUNCS)
    readers = set(_READ_FUNCS)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for a in node.names:
                if a.name in _LEDGER_FUNCS and a.asname:
                    ledger_funcs.add(a.asname)
                if (node.module or "").endswith("suppression") and a.name in _READ_FUNCS:
                    readers.add(a.asname or a.name)
    return ledger_funcs, readers


def _dotted(n: ast.AST) -> str:
    """``p`` for a name, ``self.ledger`` for an attribute chain of names, else ``""``."""
    if isinstance(n, ast.Name):
        return n.id
    if isinstance(n, ast.Attribute) and (base := _dotted(n.value)):
        return f"{base}.{n.attr}"
    return ""


def _assigned(node: ast.AST) -> tuple[list[str], ast.AST | None, bool]:
    """``(names, value, each)`` of an assignment that binds names: plain, annotated, walrus, or a ``for``
    loop (``each``: the value is the iterable, and the name takes each of its elements). Targets may be
    names or attributes (``self.ledger``). Else ``([], None, False)``."""
    if isinstance(node, ast.Assign):
        return [d for t in node.targets if (d := _dotted(t))], node.value, False
    if isinstance(node, ast.AnnAssign | ast.NamedExpr):
        return [d for d in (_dotted(node.target),) if d], node.value, False
    if isinstance(node, ast.For | ast.AsyncFor | ast.comprehension):
        return [d for d in (_dotted(node.target),) if d], node.iter, True
    return [], None, False


def direct_ledger_reads(source: str) -> list[int]:
    """Line numbers where a ``suppression_ledger()`` path (direct, wrapped in another call, or a name or
    attribute bound to one by an assignment, a walrus or a ``for`` loop over a literal holding one, under
    any import alias) reaches a reader, positionally or by keyword, anywhere but the loader."""
    tree = ast.parse(source)
    ledger_funcs, readers = _aliases(tree)
    bound: set[str] = set()

    def ledgerish(n: ast.AST | None) -> bool:
        """A ledger path: the call itself, a name or attribute bound to one, a walrus binding one, or a
        wrapper call around one (``Path(suppression_ledger(...))``, ``str(...)``)."""
        if isinstance(n, ast.NamedExpr):
            return ledgerish(n.value)
        if isinstance(n, ast.Name | ast.Attribute) and (d := _dotted(n)):
            return d in bound
        if not isinstance(n, ast.Call):
            return False
        return _name(n.func) in ledger_funcs or any(ledgerish(a) for a in n.args)

    def holds_ledger(n: ast.AST | None) -> bool:
        """An iterable literal with a ledger path among its elements (``*`` unpacked ones too)."""
        if isinstance(n, ast.Tuple | ast.List | ast.Set):
            return any(
                ledgerish(e.value if isinstance(e, ast.Starred) else e) or holds_ledger(e)
                for e in n.elts
            )
        return False

    # Repeated so a name bound from another bound name is seen.
    for _ in range(3):
        for node in ast.walk(tree):
            names, value, each = _assigned(node)
            if names and (holds_ledger(value) if each else ledgerish(value)):
                bound.update(names)

    hits: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        args = [*node.args[:1], *(k.value for k in node.keywords)]
        if isinstance(f, ast.Attribute) and f.attr in _READ_METHODS and ledgerish(f.value):
            hits.append(node.lineno)
        elif _name(f) in readers | {"open"} and any(ledgerish(a) for a in args):
            hits.append(node.lineno)
    return sorted(set(hits))


def test_no_gate_reads_the_company_ledger_outside_the_loader():
    offenders = []
    for pkg in SCANNED:
        for path in (ROOT / pkg).rglob("*.py"):
            rel = path.relative_to(ROOT).as_posix()
            if rel.startswith(LOADER) or rel in NOT_GATES or "/tests/" in rel:
                continue
            offenders += [f"{rel}:{n}" for n in direct_ledger_reads(path.read_text("utf-8"))]
    assert offenders == [], offenders


def test_control_the_detector_sees_each_shape_and_not_the_loader():
    planted = (
        "from .suppression import load_index as load_suppression_index\n"
        "from gtm_core.prospect_paths import suppression_ledger as ledger_path\n"
        "index = load_index(suppression_ledger(profile, root))\n"  # 3
        "index = load_suppression_index(suppression_ledger(profile))\n"  # 4
        "p = suppression_ledger(profile, root)\n"
        "rows = suppression.load(p)\n"  # 6
        "with p.open(newline='') as fh: pass\n"  # 7
        "with open(ledger_path(profile), encoding='utf-8') as fh: pass\n"  # 8
        "q = ledger_path(profile)\n"
        "text = q.read_text()\n"  # 10
    )
    assert direct_ledger_reads(planted) == [3, 4, 6, 7, 8, 10]
    clean = (
        "from gtm_core.suppression import load_suppression_index\n"
        "index = load_suppression_index(profile, root)\n"
        "record(suppression_ledger(profile, root), rows)\n"
        "exists = suppression_ledger(profile, root).is_file()\n"
    )
    assert direct_ledger_reads(clean) == []


def test_control_the_detector_sees_aliased_annotated_and_wrapped_reads():
    planted = (
        "from gtm_core.suppression import load_index as li\n"
        "from pathlib import Path\n"
        "index = li(suppression_ledger(profile, root))\n"  # 3: aliased reader
        "p: Path = suppression_ledger(profile, root)\n"
        "rows = load_index(p)\n"  # 5: a name bound by an annotated assignment
        "index = load_index(Path(suppression_ledger(profile, root)))\n"  # 6: wrapped path
        "text = Path(str(suppression_ledger(profile))).read_text()\n"  # 7: wrapped, then read
    )
    assert direct_ledger_reads(planted) == [3, 5, 6, 7]
    clean = (
        "from gtm_core.suppression import load_index as li\n"
        "p: Path = suppression_ledger(profile, root)\n"
        "ok = Path(suppression_ledger(profile, root)).is_file()\n"
        "record(Path(suppression_ledger(profile, root)), rows)\n"
    )
    assert direct_ledger_reads(clean) == []


def test_control_the_detector_sees_keyword_walrus_attribute_and_loop_reads():
    planted = (
        "index = load_index(path=suppression_ledger(profile, root))\n"  # 1: keyword argument
        "if (p := suppression_ledger(profile, root)).is_file():\n"
        "    rows = load(p)\n"  # 3: a name bound by a walrus
        "self.ledger = suppression_ledger(profile, root)\n"
        "rows = _read_entries(self.ledger)\n"  # 5: an attribute target
        "for f in (suppression_ledger(profile, root), *legacy(profile)):\n"
        "    held = load(f)\n"  # 7: a loop over a tuple holding one
        "for g in [Path(suppression_ledger(profile, root))]:\n"
        "    held = load_index(g)\n"  # 9: a loop over a list of a wrapped one
    )
    assert direct_ledger_reads(planted) == [1, 3, 5, 7, 9]
    clean = (
        "if (p := suppression_ledger(profile, root)).is_file():\n"
        "    record(p, rows)\n"
        "self.ledger = suppression_ledger(profile, root)\n"
        "record(path=self.ledger, entries=rows)\n"
        "for f in (suppression_ledger(profile, root), *legacy(profile)):\n"
        "    ok = f.is_file()\n"
        "for h in legacy(profile):\n"
        "    held = load(h)\n"
    )
    assert direct_ledger_reads(clean) == []


def test_control_the_detector_flags_the_old_email_tool_set_shape():
    """The shape ``open_optout_emails`` had before it moved to the loader: it read the company ledger
    itself, so a hosted workspace's other companies' opt-outs never reached the email-tool check."""
    old = (
        "from .prospect_paths import legacy_suppression_ledgers, suppression_ledger\n"
        "from .suppression import PROVIDER_DNC_REASONS, LedgerFormatError, load\n"
        "for suppression_file in (\n"
        "    suppression_ledger(profile, Path(content_root)),\n"
        "    *legacy_suppression_ledgers(profile, Path(content_root)),\n"
        "):\n"
        "    if not suppression_file.is_file():\n"
        "        continue\n"
        "    held = load(suppression_file)\n"  # 9
    )
    assert direct_ledger_reads(old) == [9]


# ── behaviour: on C1 a gate for beta honours acme's opt-out, and refuses when it cannot read it ──

OPTED_OUT = {
    "email": "person@example.test",
    "name": "Pat Example",
    "company_domain": "example.test",
}


@pytest.fixture
def c1(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "workspaces"))
    root = workspace_content_root("ws-0001")
    (root / "acme").mkdir(parents=True)
    (root / "beta").mkdir(parents=True)
    monkeypatch.setenv("GTM_CONTENT_ROOT", str(root))
    record_optouts("acme", root, [Suppression(reason="dnc-optout", **OPTED_OUT)])
    return root


@pytest.fixture
def unreadable(c1):
    ws_dir = workspace_suppression_ledger(c1).parent
    os.chmod(ws_dir, 0)
    yield c1
    # Restores an owner-only test dir; a directory needs the x bit (insecure-file-permissions).
    os.chmod(ws_dir, 0o700)  # nosemgrep


def test_the_loader_is_company_union_workspace_on_c1(c1):
    hit = suppression.load_suppression_index("beta", c1).match(OPTED_OUT)
    assert hit is not None and hit.reason == "dnc-optout" and hit.from_company == "acme"


def test_the_loader_refuses_on_c1_when_the_workspace_ledger_cannot_be_read(unreadable):
    with pytest.raises(WorkspaceLedgerUnreadable):
        suppression.load_suppression_index("beta", unreadable)


def test_a_missing_workspace_ledger_is_an_empty_one(tmp_path, monkeypatch):
    monkeypatch.setenv("GTM_WORKSPACES_ROOT", str(tmp_path / "workspaces"))
    root = workspace_content_root("ws-0002")
    root.mkdir(parents=True)
    assert not suppression.load_suppression_index("beta", root)


def _gate_wave(root):
    from gtm_core.wave_gate import unsuppressed_optouts

    return OPTED_OUT["email"] not in unsuppressed_optouts([OPTED_OUT["email"]], "beta", root)


def _gate_outreach_strict(root):
    from gtm_core.outreach_strict import read_suppression

    return any(e.email == OPTED_OUT["email"] for e in read_suppression("beta", root))


def _gate_static_pipeline(root):
    from gtm_core.static_pipeline import _load_suppressed_keys

    return OPTED_OUT["email"] in _load_suppressed_keys("beta", root)


def _gate_readiness(root):
    from gtm_core import prospect_readiness

    seen = {}

    def spy(*_a, **kw):
        seen["index"] = kw.get("suppression_index")
        return {}

    real = prospect_readiness._lane_readiness
    prospect_readiness._lane_readiness = spy
    try:
        prospect_readiness.compute_readiness("beta", [{}], [], [("lane", [{}])], content_root=root)
    except Exception:
        if "index" not in seen:  # the loader refused before any lane ran: that is the answer
            raise
        # A later error (the fixture rows are minimal) does not matter: the index was loaded.
    finally:
        prospect_readiness._lane_readiness = real
    return seen.get("index") is not None and seen["index"].match(OPTED_OUT) is not None


def _gate_lanes(root):
    from gtm_core.lanes.context import load_context

    ctx = load_context("beta", content_root=root)
    return ctx.suppression is not None and ctx.suppression.match(OPTED_OUT) is not None


def _gate_preflight(root):
    from gtm_core import preflight_report

    seq = root / "beta" / "prospects" / "sequences"
    seq.mkdir(parents=True, exist_ok=True)
    target = seq / "ready-to-load.csv"
    with target.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["email", "name", "company_domain", "suppression"])
        w.writeheader()
        w.writerow({**OPTED_OUT, "suppression": ""})
    import datetime

    inputs = preflight_report._Inputs(
        profile="beta",
        content_root=root,
        profiles_root=root.parent / "profiles",
        as_of=datetime.date.today(),
        csv_path=target,
        rows=[dict(OPTED_OUT)],
        fieldnames=["email", "name", "company_domain", "suppression"],
        acked=(),
        budget=0,
    )
    result = preflight_report._run_suppression(inputs)
    return result.status == preflight_report.FAIL


def _gate_lanes_decision(root):
    """The lanes router's per-row decision, not only the loaded context: the row is excluded."""
    from gtm_core.lanes.context import load_context
    from gtm_core.lanes.router import route_row

    routed = route_row(dict(OPTED_OUT), load_context("beta", content_root=root), None)
    return routed.lane == "excluded" and routed.trigger == "suppressed"


def _write_list(root: Path) -> Path:
    target = root / "beta" / "list.csv"
    with target.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["email", "name", "company_domain", "suppression"])
        w.writeheader()
        w.writerow({**OPTED_OUT, "suppression": ""})
    return target


def _gate_cli(main, root, capsys, *extra: str) -> bool:
    """A CLI gate that reads the ledger from the bound content root (``GTM_CONTENT_ROOT``)."""
    main(["--csv", str(_write_list(root)), "--profile", "beta", "--warn-only", *extra])
    return "suppressed: skipped 1 row(s)" in capsys.readouterr().out


def _gate_account_integrity(root, capsys):
    from gtm_core.account_integrity import main

    return _gate_cli(main, root, capsys, "--lane", "generic")


def _gate_list_fit(root, capsys):
    from gtm_core.list_fit import main

    return _gate_cli(main, root, capsys)


def _gate_consolidate(root):
    from gtm_core import prospects_consolidate as pc

    export = root / "beta" / "prospects" / "prospects-20261101-hubspot.csv"
    export.parent.mkdir(parents=True, exist_ok=True)
    with export.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["First Name", "Last Name", "Email", "Company", "Company Domain Name"])
        w.writerow(["Pat", "Example", OPTED_OUT["email"], "Example", "example.test"])
    res = pc.consolidate("beta", content_root=root, dry_run=True)
    return res["ledger_suppressions_marked"] == 1


GATES = {
    "wave_gate": _gate_wave,
    "outreach_strict": _gate_outreach_strict,
    "static_pipeline": _gate_static_pipeline,
    "readiness": _gate_readiness,
    "lanes": _gate_lanes,
    "lanes_decision": _gate_lanes_decision,
    "preflight": _gate_preflight,
    "consolidate": _gate_consolidate,
}
#: Gates that are command-line entry points and print what they skipped.
CLI_GATES = {"account_integrity": _gate_account_integrity, "list_fit": _gate_list_fit}


@pytest.mark.parametrize("gate", sorted(CLI_GATES))
def test_each_cli_gate_for_beta_excludes_acmes_opt_out(c1, gate, capsys, monkeypatch):
    monkeypatch.setenv("GTM_PROFILES_ROOT", str(c1.parent / "profiles"))
    assert CLI_GATES[gate](c1, capsys) is True


@pytest.mark.parametrize("gate", sorted(CLI_GATES))
def test_each_cli_gate_refuses_when_the_workspace_ledger_cannot_be_read(
    unreadable, gate, capsys, monkeypatch
):
    monkeypatch.setenv("GTM_PROFILES_ROOT", str(unreadable.parent / "profiles"))
    with pytest.raises(WorkspaceLedgerUnreadable):
        CLI_GATES[gate](unreadable, capsys)


@pytest.mark.parametrize("gate", sorted(GATES))
def test_each_gate_for_beta_excludes_acmes_opt_out(c1, gate):
    assert GATES[gate](c1) is True


@pytest.mark.parametrize("gate", sorted(GATES))
def test_each_gate_refuses_when_the_workspace_ledger_cannot_be_read(unreadable, gate):
    with pytest.raises((WorkspaceLedgerUnreadable, Exception)) as exc:
        GATES[gate](unreadable)
    assert "WorkspaceLedgerUnreadable" in repr(exc.value) or isinstance(
        exc.value.__cause__, WorkspaceLedgerUnreadable
    ), repr(exc.value)
