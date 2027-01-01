"""Which product a run is for, as the backend and the CLI ask it: a choice, or a refusal a client can act on.

``run_scope`` decides a run's scope for the operator's CLI and speaks in kebab-case codes and operator
wording. A caller of ``POST /v1/runs`` (or the worker that claims the run, the operator CLI, the packs
listing) needs the same decision with snake_case codes, client copy, and the list of products it could
have chosen instead. This module is that translation and nothing more: it reads no environment, makes no
network call, writes nothing, and has no web-framework dependency.

**A product is an argument, never ambient.** The caller names it; this module never fills one in. A
company with exactly one product has nothing to choose between, so an unnamed run resolves to that
product. As soon as a choice exists, an unnamed run is refused (``product_required``): it is never
defaulted. The name must be a declared product's slug, spelt exactly: a display name, a case variant or
a path is ``product_unknown`` (a slug is the only spelling a stored run, a folder name and a ledger key
agree on).

**``profiles_root`` is required, keyword-only.** The backend's root is per workspace; falling back to
the process default would read another tenant's PROFILE.md.

Two modes, matching a pack's ``[scope] requires`` (``gtm_core.packs.loader``):

* ``"ready"``: the default product, or a second product holding every file a run reads.
* ``"declared"``: any declared non-default product, however far along (the run that builds one).

An unreadable PROFILE.md raises :class:`~gtm_core.run_scope.ScopeError` (``profile-unreadable``). It is
never turned into "no products", which would switch every product guard off.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from . import run_scope
from .product_status import matrix_is_live

REQUIRES = ("ready", "declared")

#: A slug that may be shown to a skill as a ``--product`` value: letters, digits, hyphen, underscore.
_SAFE_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")

#: code -> (client copy, what to do next). The copy is the contract with the front end.
_COPY: dict[str, tuple[str, str]] = {
    "product_required": (
        "Choose which product this run is for.",
        "Name one of the listed products and start the run again.",
    ),
    "product_unknown": (
        "That product isn't one of this company's products.",
        "Use the exact name of one of the listed products.",
    ),
    "product_not_ready": (
        "This product is still being set up. Finish its files, or choose another.",
        "Finish this product's files, or choose one of the listed products.",
    ),
    "product_is_default": (
        "This is the company's default product; its knowledge is managed with the company's own files.",
        "Choose one of the company's other products.",
    ),
    "product_unavailable": (
        "This can't be done for that product.",
        "Choose another product, or ask support.",
    ),
}

#: run_scope's kebab-case code -> ours. Anything not listed is ``product_unavailable``.
_FROM_SCOPE = {
    "product-unknown": "product_unknown",
    "product-ambiguous": "product_unknown",
    "product-unsafe": "product_unknown",
    "product-not-ready": "product_not_ready",
    "product-not-set-up": "product_not_ready",
    "product-required": "product_required",
    "no-default-product": "product_required",
}


@dataclass(frozen=True)
class ProductOption:
    slug: str
    name: str
    is_default: bool


@dataclass(frozen=True)
class ProductChoice:
    """A resolved product. ``slug`` is the product the caller named (``None`` when nothing was named
    because there was nothing to choose between); ``state_slug`` is the key per-product run files use
    (``None`` keeps every legacy file name)."""

    slug: str | None
    name: str
    is_default: bool
    state_slug: str | None


class ProductRefusal(Exception):
    """A product choice was refused. ``code`` is stable snake_case; ``message`` is client copy;
    ``next_step`` says what to do; ``options`` are the products the caller could have chosen."""

    def __init__(self, code: str, options: list[ProductOption]) -> None:
        self.code = code
        self.message, self.next_step = _COPY[code]
        self.options = options
        super().__init__(self.message)


def _check_requires(requires: str) -> None:
    if requires not in REQUIRES:
        raise ValueError(f"requires must be one of {list(REQUIRES)}, got {requires!r}")


def _has_matrix(profiles_root: Path, profile: str, slug: str) -> bool:
    """Whether a second product's derived hook matrix is live. A run for it reads that matrix and may
    not borrow the default product's, so a product without one, or with one generated from angles
    that have since moved, is still being set up. The rule is ``product_status``'s, not a copy."""
    if not _SAFE_SLUG.fullmatch(slug):
        return False
    return matrix_is_live(profiles_root, profile, slug)


def _options(facts: run_scope._Facts, requires: str, profiles_root: Path) -> list[ProductOption]:
    default = facts.default
    names = {p.slug: run_scope._clean(p.name) for p in facts.products}
    if requires == "ready":
        slugs = ([default] if default is not None else []) + [
            p.slug
            for p in facts.products
            if p.slug in facts.second and _has_matrix(profiles_root, facts.profile, p.slug)
        ]
    else:
        slugs = [p.slug for p in facts.products if p.slug != default]
    return [ProductOption(s, names[s], s == default) for s in slugs]


def list_options(profile: str, *, profiles_root: Path, requires: str) -> list[ProductOption]:
    """The products a run of this ``requires`` could be for, the default product first.

    ``"ready"``: the default product plus every ready second product. ``"declared"``: every declared
    non-default product, in any state (a stray folder nobody declared is not a product).
    """
    _check_requires(requires)
    return _options(run_scope._load_facts(profile, profiles_root), requires, profiles_root)


def _named(product: object) -> str | None:
    """The slug the caller gave, or None for "nothing named". A blank string is nothing named; any
    other non-string is not a slug and falls through to ``product_unknown``."""
    if product is None:
        return None
    if isinstance(product, str):
        return product if product.strip() else None
    return ""  # not a string: no declared slug is empty, so this is `product_unknown`


def resolve_product(
    profile: str, product: str | None, *, requires: str, profiles_root: Path
) -> ProductChoice:
    """The product this run is for, or a :class:`ProductRefusal`. Never defaults when a choice exists.

    Raises :class:`~gtm_core.run_scope.ScopeError` (``profile-unreadable``) when PROFILE.md cannot be
    read, and ``ValueError`` for an unsafe ``profile`` name (a caller bug, not a client choice).
    """
    _check_requires(requires)
    facts = run_scope._load_facts(profile, profiles_root)
    options = _options(facts, requires, profiles_root)

    def refuse(code: str) -> ProductRefusal:
        return ProductRefusal(code, options)

    given = _named(product)
    declared = {p.slug: p for p in facts.products}
    if given is not None and given not in declared:
        raise refuse("product_unknown")
    if requires == "declared":
        return _declared(facts, given, refuse)
    return _ready(profile, facts, given, options, refuse, profiles_root)


def _declared(facts: run_scope._Facts, given: str | None, refuse) -> ProductChoice:
    if given is None:
        raise refuse("product_required")
    if given == facts.default:
        raise refuse("product_is_default")
    if not _SAFE_SLUG.fullmatch(given):
        raise refuse("product_unknown")  # never interpolated anywhere
    name = next(run_scope._clean(p.name) for p in facts.products if p.slug == given)
    return ProductChoice(given, name, False, given)


def _ready(
    profile: str,
    facts: run_scope._Facts,
    given: str | None,
    options: list[ProductOption],
    refuse,
    profiles_root: Path,
) -> ProductChoice:
    result = run_scope.resolve(
        profile, product=given, interactive=False, profiles_root=profiles_root
    )
    if isinstance(result, run_scope.Refusal):
        if result.code == "profile-unreadable":
            raise run_scope.ScopeError(result.code, result.message)
        raise refuse(_FROM_SCOPE.get(result.code, "product_unavailable"))
    assert not isinstance(result, run_scope.Ask)  # interactive=False never returns an Ask
    if result.product is not None and result.product not in {o.slug for o in options}:
        # run_scope lets a declared product with no files through when no second product is ready
        # (it keeps `--product X` meaning "look in X's folder"); a run for it is not ready.
        raise refuse("product_not_ready")
    is_default = result.product is None or result.product == facts.default
    return ProductChoice(result.product, result.product_display, is_default, result.state_slug)


def run_prompt_line(choice: ProductChoice) -> str:
    """The one sentence a run's prompt carries so its skill passes the right ``--product``.

    Empty when no product was named (a one-product company's default run). The name is tenant
    data that may have come from a scraped page, so it is cleaned the way ``run_scope`` cleans a
    name it prints: no gate markers, no line breaks.
    """
    if choice.slug is None:
        return ""
    name = run_scope._clean(choice.name)
    return (
        f"This run is for {json.dumps(name)}; pass `--product {choice.slug}` to `run_scope` and to every "
        "product-aware CLI."
    )
