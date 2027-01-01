"""Product-declaration limits, regexes and name/capability validation.

Split from product_declare.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import json
import re
import unicodedata

from .. import run_scope
from ..run_scope import ScopeError

__all__ = [
    "MAX_PRODUCTS",
    "MAX_NAME",
    "MAX_CAPABILITIES",
    "_SLUG_RE",
    "_CAPABILITY_RE",
    "_KEY_LINE_RE",
    "_KEY_ANY_RE",
    "_YAML_UNSAFE_RE",
    "NEXT_STEP",
    "_quote",
    "_keys",
    "_NAME_FORBIDDEN",
    "_validate",
    "_clean_name",
    "_clean_capabilities",
]


MAX_PRODUCTS = 10

MAX_NAME = 80

MAX_CAPABILITIES = 20

_SLUG_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")

_CAPABILITY_RE = re.compile(r"[a-z][a-z0-9-]{0,39}")

#: The ``products:`` key line with nothing after it but a comment, and the same key with anything.
_KEY_LINE_RE = re.compile(r"( *)products:[ \t]*(#.*)?")

_KEY_ANY_RE = re.compile(r"( *)products[ \t]*:")

#: Characters a JSON string leaves literal that YAML would fold into a line break or refuse to
#: read (C1 controls, NEL, line/paragraph separators, BOM, the two non-characters).
_YAML_UNSAFE_RE = re.compile("[\x7f-\x9f  ﻿￾￿]")

#: What a person does next, per refusal code (the CLI prints it under the sentence).
NEXT_STEP = {
    "product-slug-invalid": "Pick an id of 1 to 40 lowercase letters, digits or hyphens.",
    "product-name-invalid": "Give the product a name of 1 to 80 characters.",
    "product-capability-invalid": "Use short lowercase words with hyphens, or leave capabilities out.",
    "product-exists": "Choose a different id and name, or work on the existing product.",
    "product-limit": "Remove a product you no longer sell by hand before adding another.",
    "no-default-product": "Add default_product to PROFILE.md, naming one of its products.",
    "products-block-shape": "Fix the products list in PROFILE.md by hand, then add again.",
    "declare-unverified": "Nothing was changed. Check PROFILE.md's products block and try again.",
    "profile-unreadable": "Fix PROFILE.md so it can be read, then add again.",
    "profile-name-invalid": "Use the company's folder name.",
    "product-unknown": "Pick one of the company's products.",
    "product-edit-empty": "Give a new name, new capabilities, or both.",
    "product-update-unverified": "Nothing was changed. Contact support.",
    "last-product": "Add another product before removing this one.",
    "next-default-required": "Name which of the remaining products becomes the default.",
    "next-default-unknown": "Name one of the remaining products as the default.",
    "product-folder-unsafe": "Nothing was removed. Remove the link by hand, then try again.",
}


def _quote(value: str) -> str:
    """A YAML double-quoted scalar for ``value`` that reads back as exactly ``value``."""
    quoted = json.dumps(value, ensure_ascii=False)
    return _YAML_UNSAFE_RE.sub(lambda m: f"\\u{ord(m.group()):04x}", quoted)


def _keys(slug: str, name: str) -> set[str]:
    """Every way ``run_scope._match`` could resolve to this product: its slug and its name."""
    return {run_scope._norm(unicodedata.normalize("NFC", s)) for s in (slug, name)}


#: A product name is written into PROFILE.md, which skills read: no gate-marker brackets (U+27E6/U+27E7)
#: and no backticks, so a name cannot carry text that looks like a marker or an instruction.
_NAME_FORBIDDEN = re.compile("[\u27e6\u27e7`]")


def _validate(slug: str, name: str, capabilities: tuple[str, ...]) -> tuple[str, tuple[str, ...]]:
    if not _SLUG_RE.fullmatch(slug):
        raise ScopeError(
            "product-slug-invalid",
            "A product id is 1 to 40 characters: lowercase letters, digits and hyphens, "
            "starting with a letter or digit.",
        )
    return _clean_name(name), _clean_capabilities(capabilities)


def _clean_name(name: str) -> str:
    name = name.strip()
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        name = ""
    if not name or len(name) > MAX_NAME or _NAME_FORBIDDEN.search(name):
        raise ScopeError(
            "product-name-invalid",
            f"A product name is 1 to {MAX_NAME} characters of readable text, without backticks or the "
            "double brackets used for approval markers.",
        )
    return name


def _clean_capabilities(capabilities: tuple[str, ...]) -> tuple[str, ...]:
    seen: list[str] = []
    for cap in capabilities:
        if not _CAPABILITY_RE.fullmatch(cap):
            raise ScopeError(
                "product-capability-invalid",
                "A capability is a short lowercase word (letters, digits, hyphens), "
                "starting with a letter.",
            )
        if cap not in seen:
            seen.append(cap)
    if len(seen) > MAX_CAPABILITIES:
        raise ScopeError(
            "product-capability-invalid",
            f"A product lists at most {MAX_CAPABILITIES} capabilities.",
        )
    return tuple(seen)
