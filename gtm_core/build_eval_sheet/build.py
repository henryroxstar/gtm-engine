"""Building the golden set: sample + render the real stratum, probe and emit the injected one.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/build_eval_sheet.py (build the set).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from gtm_core.linters.outreach import Touch, lint_merge_render, render

from .. import run_scope
from ..eval_calibration import GoldenRow, build_golden_row, sample_golden_set
from ..signal_record import check_record
from .recipes import (
    INJECTION_RECIPES,
    STRUCTURALLY_INVISIBLE_RULES,
    _row_key,
    registry_recipes,
)
from .sources import all_live_rows

__all__ = [
    "_Probe",
    "_load_premise_vocab",
    "_load_registry",
    "build_golden_set",
    "build_injected_golden_rows",
    "build_real_golden_rows",
]


# --------------------------------------------------------------------------- build the set


def build_real_golden_rows(
    pool: list[dict], touches_by_spec: dict, n_real: int, seed: str = ""
) -> tuple[list[GoldenRow], list[dict]]:
    """Sample + render ``n_real`` clean rows. Returns (golden rows, chosen raw rows) —
    the raw rows are needed by the caller to exclude them from the injection draw."""
    chosen = sample_golden_set(pool, n_real=n_real, seed=seed)
    out = []
    for row in chosen:
        touches = touches_by_spec.get(row["__spec"], [])
        t1 = next((t for t in touches if t.number == 1), None)
        if t1 is None:
            continue
        subject = render(t1.subject, row) or (touches[0].subject if touches else "")
        body = render(t1.body, row)
        out.append(
            build_golden_row(
                spec=row["__spec"],
                csv=row["__csv"],
                touch=1,
                email=row.get("email") or "",
                subject=subject,
                body=body,
                context={"title": row.get("title"), "company": row.get("company")},
                injected=False,
            )
        )
    return out, chosen


_SIGNOFF_RE = re.compile(r"^Sign-off:\s*(\S+)", re.MULTILINE)


class _Probe:
    """Runs the real outbound gates over one candidate mutation, and caches what it can.

    Its whole job is to answer *did this recipe plant the rule it names?* — the check that
    distinguishes a planted defect from a changed sentence. Kept as an object rather than a
    nest of closures so the caches (one spec read per spec, one clean lint per donor) are
    explicit, and so :meth:`planted` can be exercised directly by a test without building a
    whole sheet around it.
    """

    def __init__(self, touches_by_spec: dict, *, premise_vocab=None, registry=None) -> None:
        self._touches_by_spec = touches_by_spec
        self._premise_vocab = premise_vocab
        self._registry = registry
        self._spec_texts: dict[str, str] = {}
        self._clean_rules: dict[str, frozenset[str]] = {}

    def _spec_text(self, row: dict) -> str:
        """The donor's own spec, read once. ``lint_premise`` and the derivation rules judge
        the SPEC, not the render, so a probe that passed ``""`` here would report every
        spec-scoped recipe unusable and quietly shrink the sheet to the row-scoped ones."""
        path = str(row.get("__spec") or "")
        if path not in self._spec_texts:
            p = Path(path)
            self._spec_texts[path] = p.read_text(encoding="utf-8") if p.is_file() else ""
        return self._spec_texts[path]

    def _lint(self, touch, row: dict) -> frozenset[str]:
        """Every rule id the outbound gates raise against ONE touch rendered over ONE row.

        Two raisers, because the recipes span two gates and a probe that knew only one
        would report the other's rules as unplantable: the copy/merge gate
        (``lint_merge_render``, which also folds in ``merge_hygiene.check_row``, the premise
        rule and the derivation rules) and the research-record gate
        (``signal_record.check_record``, which owns :data:`RESEARCH_RECORD_RULES`).

        The sign-off comes off the donor's own spec header for the reason the CLI reads it
        there: a placeholder default makes every CTA rule inspect the signature line.
        """
        spec_text = self._spec_text(row)
        m = _SIGNOFF_RE.search(spec_text)
        violations, _ = lint_merge_render(
            [touch],
            [row],
            signoff=m.group(1) if m else "Alex",
            spec_text=spec_text,
            premise_vocab=self._premise_vocab,
            registry=self._registry,
        )
        return frozenset({v.rule for v in violations} | {f.rule for f in check_record(row)})

    def _subject_and_body(self, row: dict) -> tuple[str, str]:
        t1 = self.touch_one(row)
        assert t1 is not None  # both callers check touch_one before asking for subject/body
        return (render(t1.subject, row) or t1.subject, render(t1.body, row))

    def _as_touch(self, subject: str, body: str):
        """A one-touch spec whose template IS the finished text, so ``render`` is the
        identity on it and the gate sees exactly the bytes the labeler will."""
        return Touch(number=1, day=1, subject=subject, body=body)

    def _clean(self, row: dict, kind: str) -> frozenset[str]:
        """What the UNMUTATED donor already raises — measured the SAME WAY the mutant will
        be, and cached per (row, kind).

        The two kinds are not interchangeable and a single baseline would be the §R18
        failure in miniature. A ``row`` recipe keeps the real template, so rules that read
        a merge tag (``lint_signal_relevance`` wants a ``{{Why Now}}`` to decide the signal
        is even used) can still fire. A ``text`` recipe mutates the RENDER, which no
        template can express, so both sides are linted as a pre-rendered touch. Comparing a
        pre-rendered mutant against a templated baseline would report every tag-dependent
        rule as "newly raised" and call a no-op mutation a planted defect.

        Known and deliberate consequence of the ``text`` shape: a rule that judges the
        TEMPLATE sees this donor's merged values as if the author had typed them, so a
        company name carrying a digit puts ``proof-status`` in the baseline and the recipe
        moves to the next donor. That errs toward refusing a usable donor rather than
        crediting an unplanted defect, which is the direction this whole check exists to
        err in.
        """
        key = f"{_row_key(row)}|{kind}"
        if key not in self._clean_rules:
            t1 = self.touch_one(row)
            if t1 is None:
                self._clean_rules[key] = frozenset()
            elif kind == "row":
                self._clean_rules[key] = self._lint(t1, row)
            else:
                self._clean_rules[key] = self._lint(
                    self._as_touch(*self._subject_and_body(row)), row
                )
        return self._clean_rules[key]

    def touch_one(self, row: dict):
        return next(
            (t for t in self._touches_by_spec.get(row["__spec"], []) if t.number == 1), None
        )

    def changed(self, recipe: dict, row: dict) -> tuple[str, str, dict] | None:
        """The mutated ``(subject, body, row)`` when this recipe visibly changes this
        donor's render, else ``None``. One implementation, so the viability sweep and the
        emission sweep cannot disagree about what "visible" means. The row comes back too
        because a ``kind="row"`` recipe's defect lives in it, and the fires check has to
        lint the mutated row rather than the donor's."""
        if not recipe["donor_ok"](row):
            return None
        t1 = self.touch_one(row)
        if t1 is None:
            return None
        clean_subject, clean_body = self._subject_and_body(row)
        mutated_row = row
        if recipe["kind"] == "row":
            mutated_row = recipe["fn"](row)
            subject = render(t1.subject, mutated_row) or t1.subject
            body = render(t1.body, mutated_row)
        else:
            subject, body = recipe["fn"](clean_subject, clean_body)
        # The load-bearing check: did the labeler's view actually change?
        if (subject, body) == (clean_subject, clean_body):
            return None
        return subject, body, mutated_row

    def planted(self, recipe: dict, row: dict) -> tuple[str, str] | None:
        """The mutated ``(subject, body)`` when this recipe visibly changes this donor's
        render AND plants the rule it names, else ``None``.

        Ordered cheap-first on purpose: a recipe whose defect never renders (the
        ``last-name-symbols`` class) is rejected by :meth:`changed` and costs no gate run at
        all, so the lint is spent only where a mutation is genuinely a candidate.
        """
        mutated = self.changed(recipe, row)
        if mutated is None:
            return None
        subject, body, mutated_row = mutated
        rule = recipe["rule"]
        if rule in self._clean(row, recipe["kind"]):
            # Already broken before the mutation: labelling this "planted" would credit the
            # recipe with a defect the donor arrived with, and the operator's label would be
            # attributed to a mutation that changed nothing about why the rule fires.
            return None
        after = (
            self._lint(self.touch_one(row), mutated_row)
            if recipe["kind"] == "row"
            else self._lint(self._as_touch(subject, body), row)
        )
        return (subject, body) if rule in after else None


def build_injected_golden_rows(
    pool: list[dict],
    touches_by_spec: dict,
    recipes: list[dict],
    n_injected: int,
    *,
    premise_vocab: dict | None = None,
    registry=None,
) -> tuple[list[GoldenRow], list[str]]:
    """Draw ``n_injected`` DIFFERENT rows (round-robin over ``recipes`` so the mix is
    diverse, not n copies of recipe 1) and apply one mutation each.

    Returns ``(rows, unusable_rules)``.

    **And a mutation only counts if it plants the defect it CLAIMS to plant.** The
    visible-change check below is necessary and was never sufficient: a recipe can change
    the text and still fail to raise the rule it is stamped with — because the rule
    retired, because the copy moved out from under a phrase match, or because the recipe
    was wrong about what the rule reads. Eight recipes were in exactly that state on
    2026-09-24 (see :data:`INJECTION_RECIPES`), ~8 of every ~20 sheet rows, and the visible-
    change check passed every one of them: the text HAD changed. So the test is
    differential and runs the real gate — the named rule must fire on the mutant and must
    NOT already fire on the unmutated donor. The second half matters as much as the first:
    a donor whose clean render already trips the rule would be recorded as carrying a
    planted defect that was there before anyone planted anything.

    ``premise_vocab`` and ``registry`` are the two inputs the gate needs before it can
    raise ``premise-unsupported`` and the derivation rules. Without them those rules cannot
    fire, so a recipe naming one is reported unusable rather than emitted unverified — the
    same fail-closed direction as everything else here.

    **A mutation only counts if it changes what the labeler will actually see.** Found
    2026-08-20 by running a blind judge pass over the first real sheet and scoring it
    against this file's own ground truth: 4 of 20 planted defects were "missed", and none
    of the four was a judging failure —

    * ``last-name-symbols`` / ``email-domain-mismatch`` — those fields never render into
      touch 1's body, and the sheet withholds the address as PII, so the defect was
      *invisible on the page by construction*;
    * ``company-allcaps`` — ``{{Company}}`` does not appear in touch 1 of the technical
      variant, so uppercasing it changed nothing a reader could see;
    * ``hedge-missing`` — the recipe stripped ``"Tell me if you've got this covered"``
      while the shipped copy says ``"Tell me if this is already handled"``, so the
      mutation **silently no-opped** and a perfectly clean row was recorded as carrying a
      planted defect.

    Both failure modes corrupt P2 the same way, and in the most dangerous possible
    direction: :func:`gtm_core.eval_calibration.rule_lifecycle_report` reads "fires, but
    no labeled injected instance was penalised" as **delete-candidate**, so four working
    rules would have been retired on evidence that was an artifact of the sheet, not a
    fact about the rules. Verifying the render actually changed subsumes both — an
    invisible mutation and a no-op mutation are the same thing from the labeler's side,
    and neither belongs on a human labeling sheet. (Those rules keep their real negative
    control in ``tests/linter/test_merge_render_mutation_suite.py``, which asserts against
    the linter directly and does not care whether a human could see the defect.)
    """
    ranked = sorted(pool, key=_row_key)
    probe = _Probe(touches_by_spec, premise_vocab=premise_vocab, registry=registry)
    _planted = probe.planted

    out: list[GoldenRow] = []
    used_rows: set[str] = set()
    applied: set[str] = set()
    i = 0
    # Bounded sweep: for each recipe in round-robin order, walk donors until one produces a
    # visibly-changed render that RAISES the recipe's own rule. A recipe that never does is
    # reported, never silently kept.
    while len(out) < n_injected and i < len(recipes) * max(1, len(ranked)):
        recipe = recipes[i % len(recipes)]
        i += 1
        for row in ranked:
            key = _row_key(row)
            if key in used_rows:
                continue
            mutated = _planted(recipe, row)
            if mutated is None:
                continue
            subject, body = mutated
            used_rows.add(key)
            applied.add(recipe["rule"])
            out.append(
                build_golden_row(
                    spec=row["__spec"],
                    csv=row["__csv"],
                    touch=1,
                    # The real email, unmodified — the caller already excludes every row
                    # chosen for the real stratum from this pool, so no row_id collision
                    # is possible; suffixing it would only corrupt the field P3's
                    # reconciliation joins outcomes on.
                    email=row.get("email") or "",
                    subject=subject,
                    body=body,
                    context={"title": row.get("title"), "company": row.get("company")},
                    injected=True,
                    injected_rule=recipe["rule"],
                )
            )
            break
    # Viability is a property of the RECIPE and the COPY, never of ``n_injected``. Deriving
    # it from `applied` alone made it a property of the budget: the emission sweep stops at
    # `n_injected` successes, so every recipe the rotation had not yet reached was reported
    # as "its defect never became visible". Measured on a live tenant corpus 2026-09-22,
    # same recipes and same copy: 11 unusable at `--n-injected 12`, 7 at 16, 5 at 18, 3 at
    # 20. That number is fed to `eval_calibration --not-human-visible`, where it means "no
    # human could see this defect, so absence of a penalty is meaningless" — a claim about
    # the sheet that silently became a claim about the operator's budget, hiding working
    # rules from the only report that can retire them. `applied` short-circuits the walk, so
    # a recipe that already produced a row costs nothing here.
    #
    # Since 2026-09-24 the sweep asks `planted`, not `changed`: "viable" now means the
    # recipe plants ITS OWN rule on some donor, not merely that it moves some bytes. A
    # recipe that changes the text and raises nothing is a recipe whose label is wrong, and
    # reporting it as viable is what let eight dead ones go on stamping sheet rows.
    viable = {
        r["rule"]
        for r in recipes
        if r["rule"] in applied or any(_planted(r, row) for row in ranked)
    }
    unusable = sorted(({r["rule"] for r in recipes} - viable) | set(STRUCTURALLY_INVISIBLE_RULES))
    return out, unusable


def _load_premise_vocab(
    profile: str, *, overlay: str | None = None, product: str | None = None
) -> dict | None:
    """The tenant's premise vocabulary, or ``None`` when it ships none.

    ``{}`` and ``None`` are the same thing to ``lint_premise`` — both switch the check off —
    so this normalises to ``None``, which is the value the CLI's own loader passes and the
    one this module's "the rule cannot fire, so the recipe is unusable" branch reads.
    """
    from ..hook_coverage import load_premise_vocab

    return load_premise_vocab(profile, overlay=overlay, product=product) or None


def _load_registry(profile: str, *, overlay: str | None = None, product: str | None = None):
    """The tenant's fact registry, or ``None`` with a loud reason on stderr.

    Same shape and the same argument as the linter CLI's ``_load_registry``: a tenant that
    has not written ``claims.toml`` still gets a sheet, and the derivation recipes come back
    in ``unusable`` rather than being emitted with a rule nothing could raise. The reason is
    printed because "off" must never be mistaken for "clean" — the registry has its own
    gate, and the notice names it.
    """
    from ..messaging.registry import RegistryError
    from ..messaging.registry import load as _load

    try:
        return _load(profile, overlay=overlay, product=product)
    except RegistryError as exc:
        first = str(exc).splitlines()[0] if str(exc) else "unreadable"
        print(
            f"note: derivation injections OFF for {profile!r} — registry did not load "
            f"({first}). Run `uv run python -m gtm_core.messaging check --profile {profile}`.",
            file=sys.stderr,
        )
        return None


def build_golden_set(
    profile: str,
    *,
    n_real: int = 80,
    n_injected: int = 20,
    content_root: Path | None = None,
    campaign: str | None = None,
    seed: str = "",
    include_drafts: bool = False,
    overlay: str | None = None,
    product: str | None = None,
) -> tuple[list[GoldenRow], list[str]]:
    """Returns ``(rows, unusable_rules)`` — the second element names every recipe whose
    defect never became visible in a rendered touch 1, or that never raised the rule it
    names, so a caller can report it rather than let the sheet quietly under-cover those
    rules (see :func:`build_injected_golden_rows`).

    The profile's premise vocabulary and fact registry are loaded here, once, and handed
    down for two jobs: they are what lets ``registry_recipes`` build the derivation
    injections out of this tenant's own facts, and what lets the gate raise
    ``premise-unsupported`` / ``claim-status`` / ``proof-status`` at all when the planted-
    defect check asks it to. Either being absent narrows the sheet; neither is fatal, and
    the recipes that depended on it come back in ``unusable`` rather than going out
    unverified."""
    product = run_scope.require(profile, product).product
    pool, touches_by_spec = all_live_rows(
        profile,
        content_root,
        campaign=campaign,
        include_drafts=include_drafts,
        overlay=overlay,
        product=product,
    )
    if not pool:
        scope = f" campaign {campaign!r}" if campaign else ""
        raise ValueError(f"no live rows found for profile {profile!r}{scope} — check cells.toml")
    real, chosen = build_real_golden_rows(pool, touches_by_spec, n_real, seed=seed)
    chosen_keys = {_row_key(row) for row in chosen}
    remaining = [row for row in pool if _row_key(row) not in chosen_keys]
    premise_vocab = _load_premise_vocab(profile, overlay=overlay, product=product)
    registry = _load_registry(profile, overlay=overlay, product=product)
    recipes = INJECTION_RECIPES + (registry_recipes(registry) if registry is not None else [])
    injected, unusable = build_injected_golden_rows(
        remaining,
        touches_by_spec,
        recipes,
        n_injected,
        premise_vocab=premise_vocab,
        registry=registry,
    )
    return real + injected, unusable
