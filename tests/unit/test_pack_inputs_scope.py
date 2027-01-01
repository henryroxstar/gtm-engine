"""The ``[scope]`` table of a pack's ``inputs.toml`` (C1): the run is for ONE named product.

``scope`` holds exactly one key, ``requires``, from the closed set ``{"ready", "declared"}``. It is a
declaration only: nothing here (or in the loader) fills a product in from a profile. An unknown
top-level table refuses at load, where it used to be ignored without a word.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from gtm_core.packs.loader import (
    PackInputs,
    PackInputScope,
    PackValidationError,
    load_pack_inputs,
)

REPO = Path(__file__).resolve().parents[2]
SHIPPED = sorted((REPO / "packs").glob("*/inputs.toml"))


def _load(tmp_path: Path, body: str) -> PackInputs:
    path = tmp_path / "inputs.toml"
    path.write_text(body, encoding="utf-8")
    return load_pack_inputs(path)


def _rule(tmp_path: Path, body: str) -> str:
    with pytest.raises(PackValidationError) as err:
        _load(tmp_path, body)
    return err.value.rule


@pytest.mark.parametrize("requires", ["ready", "declared"])
def test_scope_parses(tmp_path, requires):
    inputs = _load(tmp_path, f'[scope]\nrequires = "{requires}"\n')
    assert inputs.scope == PackInputScope(requires=requires)


def test_absent_scope_is_none(tmp_path):
    assert _load(tmp_path, '[[settings]]\nkey = "region"\nsource = "ask"\n').scope is None
    assert PackInputs().scope is None
    assert load_pack_inputs(tmp_path / "missing.toml").scope is None


def test_scope_sits_beside_the_other_tables(tmp_path):
    inputs = _load(
        tmp_path,
        '[[integrations]]\nprovider = "saleshandy"\nrequired = false\n\n'
        '[scope]\nrequires = "ready"\n',
    )
    assert inputs.scope == PackInputScope("ready")
    assert [i.provider for i in inputs.integrations] == ["saleshandy"]


@pytest.mark.parametrize("value", ['"all"', '"Ready"', '""', "true", "1", '["ready"]'])
def test_requires_outside_the_closed_set_refuses(tmp_path, value):
    assert _rule(tmp_path, f"[scope]\nrequires = {value}\n") == "invalid_scope"


def test_an_extra_key_refuses(tmp_path):
    assert _rule(tmp_path, '[scope]\nrequires = "ready"\ndefault = "core"\n') == "invalid_scope"


def test_a_key_other_than_requires_refuses(tmp_path):
    assert _rule(tmp_path, '[scope]\nproduct = "core"\n') == "invalid_scope"


def test_an_empty_scope_table_refuses(tmp_path):
    assert _rule(tmp_path, "[scope]\n") == "invalid_scope"


@pytest.mark.parametrize(
    "body",
    ['scope = "ready"\n', 'scope = ["ready"]\n', '[[scope]]\nrequires = "ready"\n'],
    ids=["string", "list", "array-of-tables"],
)
def test_a_scope_that_is_not_a_table_refuses(tmp_path, body):
    assert _rule(tmp_path, body) == "invalid_scope"


@pytest.mark.parametrize("table", ["sttings", "scopes", "product", "tenant", "defaults"])
def test_an_unknown_top_level_table_refuses(tmp_path, table):
    assert _rule(tmp_path, f'[{table}]\nrequires = "ready"\n') == "unknown_inputs_table"


def test_an_unknown_top_level_array_table_refuses(tmp_path):
    body = '[[integrations]]\nprovider = "saleshandy"\n\n[[extras]]\nname = "x"\n'
    assert _rule(tmp_path, body) == "unknown_inputs_table"


def test_an_unknown_top_level_scalar_refuses(tmp_path):
    assert _rule(tmp_path, 'product = "core"\n') == "unknown_inputs_table"


def test_a_settings_key_named_product_refuses_beside_scope(tmp_path):
    body = '[[settings]]\nkey = "product"\nsource = "ask"\n\n[scope]\nrequires = "ready"\n'
    assert _rule(tmp_path, body) == "reserved_input_key"


def test_a_settings_key_named_product_refuses_whatever_the_table_order(tmp_path):
    body = '[scope]\nrequires = "declared"\n\n[[settings]]\nkey = "product"\nsource = "derive"\n'
    assert _rule(tmp_path, body) == "reserved_input_key"


def test_a_settings_key_named_product_is_allowed_without_scope(tmp_path):
    inputs = _load(tmp_path, '[[settings]]\nkey = "product"\nsource = "ask"\n')
    assert [s.key for s in inputs.settings] == ["product"]


def test_other_settings_keys_are_allowed_beside_scope(tmp_path):
    body = '[[settings]]\nkey = "products"\nsource = "ask"\n\n[scope]\nrequires = "ready"\n'
    assert _load(tmp_path, body).scope == PackInputScope("ready")


def test_scope_is_never_filled_in_from_anything(tmp_path):
    """A declaration holds `requires` and nothing else; there is no product field to fill."""
    scope = _load(tmp_path, '[scope]\nrequires = "ready"\n').scope
    assert scope is not None and not hasattr(scope, "product")
    assert list(scope.__dataclass_fields__) == ["requires"]


def test_there_is_at_least_one_shipped_inputs_toml():
    assert SHIPPED


@pytest.mark.parametrize("path", SHIPPED, ids=lambda p: p.parent.name)
def test_every_shipped_inputs_toml_loads(path):
    assert isinstance(load_pack_inputs(path), PackInputs)


def test_the_prospecting_pack_declares_scope_ready():
    assert load_pack_inputs(REPO / "packs" / "prospecting" / "inputs.toml").scope == (
        PackInputScope("ready")
    )
