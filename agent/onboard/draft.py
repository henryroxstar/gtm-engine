"""Turn a model's reply into a ProfileDraft: parse it, normalize it, hold it to the schema.

No model call, no network and no spend here; :mod:`agent.onboard.extract` does those.
"""

from __future__ import annotations

import functools
import json
import logging
from pathlib import Path

from .errors import OnboardingExtractError

_log = logging.getLogger(__name__)

#: The ProfileDraft contract. ``agent/onboard/draft.py`` -> repo root is two parents up.
_DRAFT_SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schemas" / "profile-draft.schema.json"


def _strip_fence(text: str) -> str:
    """Strip markdown code fences (```json...``` or ```...```) from LLM output.

    Searches forward for the closing fence rather than anchoring at the last line,
    so trailing prose after the fence is safely dropped.
    """
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    lines = stripped.splitlines()
    # Skip the opening fence line (e.g. ```json or ```)
    start = 1
    # Find the closing ``` from index 1 forward
    end = next(
        (i for i in range(start, len(lines)) if lines[i].strip() == "```"),
        len(lines),
    )
    return "\n".join(lines[start:end]).strip()


@functools.lru_cache(maxsize=1)
def _draft_schema() -> dict:
    return json.loads(_DRAFT_SCHEMA_PATH.read_text(encoding="utf-8"))


def _without_values(error: str) -> str:
    """A validator error with nothing the model wrote in it: these messages are logged.

    The path is schema keys and list indices. ``missing required`` and ``expected type`` name only
    the schema's fields and a Python type; every other message quotes the draft, so it is replaced.
    """
    path, _, problem = error.partition(": ")
    if problem.startswith("additional property"):
        problem = "additional property not allowed"
    elif not problem.startswith(("missing required", "expected type")):
        problem = "does not match the schema"
    return f"{path}: {problem}"


def _validate_draft(draft: dict) -> None:
    """Refuse a draft that does not match ``schemas/profile-draft.schema.json``.

    The schema is the single source of truth for the draft's shape, and this is the only place a
    live model's output ever meets it. Until 2026-09-17 nothing did: the schema was checked only in
    ``tests/agent/test_onboard_schema.py``, against hand-written fixtures, so a model that returned
    ``pillars`` as a list of objects instead of strings reached ``render_profile.py``, where
    ``", ".join(pillars)`` raised a ``TypeError`` and the caller got a bare 500 (issue #267). Every
    other list the renderer joins the same way — ``voice.principles``/``ban_list``/``examples``,
    ``company.markets``, ``gaps``, product ``capabilities`` — is item-typed by the same schema and
    so is covered by the same check. Checking the whole contract once is the point: a per-field
    guard for ``pillars`` alone would leave the next field to be found in production.

    The capability check stays separate: ``KNOWN_CAPABILITIES`` is a registry, not a shape, and the
    schema cannot express it.
    """
    from gtm_core.capability_registry import KNOWN_CAPABILITIES
    from gtm_core.minischema import validate

    errors = validate(draft, _draft_schema())
    if errors:
        raise OnboardingExtractError(
            "ProfileDraft does not match profile-draft.schema.json: "
            + "; ".join(map(_without_values, errors))
        )

    for i, product in enumerate(draft.get("products", [])):
        for j, cap in enumerate(product.get("capabilities", [])):
            if cap and cap not in KNOWN_CAPABILITIES:
                raise OnboardingExtractError(
                    f"$.products[{i}].capabilities[{j}]: Unknown capability. "
                    f"Known: {sorted(KNOWN_CAPABILITIES)}"
                )


def _drop_optional_nulls(value: object, schema: dict) -> None:
    """Remove ``"key": null`` where the schema makes ``key`` optional and does not accept null.

    A model writes null for "nothing to say here" (issue #1034: ``technical_notes``). Leaving the
    key out says the same and passes. A required field, or one whose schema takes null, is left
    for the validator to judge.
    """
    if isinstance(value, list):
        for item in value:
            _drop_optional_nulls(item, schema.get("items", {}))
    elif isinstance(value, dict):
        required = schema.get("required", [])
        for key, sub in schema.get("properties", {}).items():
            if key not in value:
                continue
            kind = sub.get("type")
            takes_null = kind is None or "null" in (kind if isinstance(kind, list) else [kind])
            if value[key] is None and key not in required and not takes_null:
                del value[key]
            else:
                _drop_optional_nulls(value[key], sub)


def _pin_source(draft: dict, source: str | None, source_type: str | None) -> None:
    """Set ``source`` from the request, before validation (issue #1034).

    Where it came from is the server's fact, not the model's, so the model's label must not be
    able to reject the draft. With no ``source`` to hand, an unknown ``type`` becomes ``text``.
    """
    if source is not None:
        draft["source"] = {"type": source_type or "text", "value": source}
        return
    block = draft.get("source")
    allowed = _draft_schema()["properties"]["source"]["properties"]["type"]["enum"]
    if isinstance(block, dict) and "type" in block and block["type"] not in allowed:
        _log.warning("the model's source.type is not in the schema; recorded as text")
        block["type"] = "text"


def _coerce_draft(draft: dict) -> dict:
    """Normalize draft fields emitted by models before schema validation.

    1. Coerce `pillars` from dictionaries/objects to strings if the model returns objects
       (e.g. [{"name": "...", "description": "..."}]).
    2. Default missing `references` in `products` to `[]` (common when source is plain text).
    3. Strip unprompted provenance wrappers like `source` in `brand` that trip `additionalProperties: false`.
    4. Drop ``null`` from optional fields that do not accept it (:func:`_drop_optional_nulls`).
    """
    if not isinstance(draft, dict):
        return draft

    # 1. Coerce pillars
    pillars = draft.get("pillars")
    if isinstance(pillars, list):
        coerced_pillars = []
        for p in pillars:
            if isinstance(p, dict):
                val = p.get("name") or p.get("theme") or p.get("title") or p.get("pillar")
                if val and isinstance(val, str):
                    coerced_pillars.append(val.strip())
                else:
                    str_vals = [
                        str(v).strip() for v in p.values() if isinstance(v, (str, int, float))
                    ]
                    coerced_pillars.append(str_vals[0] if str_vals else json.dumps(p))
            elif isinstance(p, str):
                coerced_pillars.append(p)
            elif p is not None:
                coerced_pillars.append(str(p))
        draft["pillars"] = coerced_pillars

    # 2. Default missing references in products
    products = draft.get("products")
    if isinstance(products, list):
        for prod in products:
            if isinstance(prod, dict) and "references" not in prod:
                prod["references"] = []

    # 3. Handle brand provenance wrapper if emitted
    brand = draft.get("brand")
    if isinstance(brand, dict):
        brand.pop("source", None)

    # 4. Optional fields the model filled with null
    _drop_optional_nulls(draft, _draft_schema())

    return draft


def _parse_and_validate_draft(
    raw_json: str, *, source: str | None = None, source_type: str | None = None
) -> dict:
    """Parse JSON, strip markdown fences, validate against the ProfileDraft schema.

    Validation is the schema's job (:func:`_validate_draft`), not a hand-rolled field list —
    ``gtm_core.minischema`` is the in-repo, stdlib-only validator and is importable from runtime
    code with no ``sys.path`` manipulation. ``tests/contracts/minijsonschema`` re-exports it, so CI
    and this code path check the same contract with the same implementation.
    """
    text = _strip_fence(raw_json)

    try:
        draft = json.loads(text)
    except json.JSONDecodeError as exc:
        raise OnboardingExtractError(f"Brain returned invalid JSON: {exc}") from exc

    if not isinstance(draft, dict):
        raise OnboardingExtractError(f"Expected a JSON object, got {type(draft).__name__}")

    _pin_source(draft, source, source_type)
    _coerce_draft(draft)
    _validate_draft(draft)

    return draft
