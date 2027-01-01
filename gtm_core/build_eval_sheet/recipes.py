"""Injection recipes: one crafted defect per real row, row- and text-scoped.

PI-R4.1 Batch 6.5: moved verbatim from gtm_core/build_eval_sheet.py (injection recipes).
"""

from __future__ import annotations

import hashlib

from gtm_core.linters.outreach.rules_derivation import _figures

__all__ = [
    "INJECTION_RECIPES",
    "RESEARCH_RECORD_RULES",
    "STRUCTURALLY_INVISIBLE_RULES",
    "_insert_sentence",
    "_mutate_row",
    "_mutate_text",
    "_prose_lines",
    "_replace_offer",
    "_row_key",
    "registry_recipes",
]


# --------------------------------------------------------------------------- injection recipes

#: Each recipe mutates ONE thing away from a real, otherwise-unmodified row/render —
#: the real-data analogue of the mutation suite's synthetic fixtures. ``kind="row"``
#: mutates the row dict (caller re-renders from it); ``kind="text"`` mutates the already-
#: rendered subject/body directly. ``donor_ok`` filters which real rows this recipe may
#: be applied to (e.g. persona-lead-mismatch needs a non-security seat to mean anything).
#:
#: **The ``rule`` field is a claim about the gate, and it is now verified.** It is stamped
#: onto the internal record as ``injected_rule`` and is the key
#: :func:`gtm_core.eval_calibration.rule_lifecycle_report` buckets operator labels under, so
#: a recipe naming a rule the gate cannot raise plants a defect attributed to nothing. That
#: is not hypothetical: on 2026-09-24 the FR3 retirement deleted 25 rules and EIGHT recipes
#: here kept naming them — ``credit-is-verdict``, ``problem-asserts-internals``,
#: ``cta-omits-gap``, ``offer-not-a-solution-overview``, ``specificity``, ``hedge-missing``,
#: ``cta-overclaim``, ``cta-bundled`` — roughly a third of every sheet. The recipes are gone;
#: what stops the next eight is :func:`build_injected_golden_rows`'s differential check,
#: which requires the named rule to fire on the MUTANT and not on the DONOR before a row is
#: emitted at all.


def _mutate_row(rule: str, fn):
    return {"rule": rule, "kind": "row", "fn": fn, "donor_ok": lambda row: True}


def _mutate_text(rule: str, fn, donor_ok=lambda row: True):
    return {"rule": rule, "kind": "text", "fn": fn, "donor_ok": donor_ok}


#: Rules raised by the RESEARCH-RECORD gate (:func:`gtm_core.signal_record.check_record`)
#: rather than by the copy linter, so their absence from ``outreach.ALL_RULE_IDS`` is
#: correct and not staleness. Named here so the catalogue test can tell "raised somewhere
#: else" from "retired", and pinned by a positive control that makes ``check_record``
#: actually emit each of them (§R12) — a list nobody exercises is how the first eight
#: survived.
RESEARCH_RECORD_RULES: tuple[str, ...] = (
    "relation-competitor",
    "relation-regulator",
    "signal-subject-mismatch",
)

#: Rules whose defect lives in the spec's FRONT BLOCK and never reaches a rendered body, so
#: no labeling sheet can ever carry one. ``slot-attribution`` fires on a ``slot_<id>:`` line
#: that is missing or contradicts the declared angle; the bodies render byte-identically
#: either way, which is the whole reason a reviewer could not check provenance by reading
#: the email. A recipe for it would be a mutation that changes nothing a labeler sees —
#: precisely the no-op this module's own comment warns about — so it is DECLARED invisible
#: instead, and joins the ``unusable`` list :func:`build_golden_set` hands to
#: ``eval_calibration --not-human-visible``. That band is never a delete candidate, which is
#: the honest verdict: absence of a human penalty says nothing about a defect no human saw.
STRUCTURALLY_INVISIBLE_RULES: tuple[str, ...] = ("slot-attribution",)


#: Positional edits on a rendered body, used by the copy recipes below. A body is one
#: sentence per line: greeting, blank, prose paragraphs, blank, sign-off.
#:
#: These are POSITIONAL on purpose. The recipes that went stale did so because they matched
#: a phrase ("Tell me if you've got this covered") that the copy later stopped using, and a
#: recipe that silently no-ops records a clean row as carrying a planted defect. "The line
#: before the sign-off" and "the paragraph after the greeting" survive a rewrite of the
#: words; a quoted sentence does not. See PENDING.md EC8.


def _prose_lines(body: str) -> list[int]:
    return [i for i, line in enumerate(body.split("\n")) if line.strip()]


def _insert_sentence(body: str, sentence: str, *, after: int) -> str:
    """Insert ``sentence`` as its own paragraph after the ``after``-th non-empty line."""
    lines = body.split("\n")
    idx = _prose_lines(body)
    if len(idx) <= after:
        return body
    return "\n".join(lines[: idx[after] + 1] + ["", sentence] + lines[idx[after] + 1 :])


def _replace_offer(body: str, sentence: str) -> str:
    """Replace the last prose line — the ask — leaving the sign-off in place."""
    lines = body.split("\n")
    idx = _prose_lines(body)
    if len(idx) < 2:
        return body
    lines[idx[-2]] = sentence
    return "\n".join(lines)


INJECTION_RECIPES = [
    # --- the FR3 retirement (2026-09-24) -------------------------------------------
    #
    # Eight COPY recipes stood at the top of this list until 2026-09-24, four of them added
    # only two days earlier (PENDING.md EC8) for rules the catalogue had just gained. FR3
    # retired 25 rules and every one of the eight named a rule that no longer exists:
    # `credit-is-verdict`, `problem-asserts-internals`, `cta-omits-gap`,
    # `offer-not-a-solution-overview`, `specificity`, `hedge-missing`, `cta-overclaim`,
    # `cta-bundled`. Their intent did not vanish — it moved to the quality card's
    # `fact_earns_its_place` / `claim_within_status` / `bridge_depends_on_fact` /
    # `frame_fits_seat` questions (`outreach.model`'s retirement block is the mapping's
    # home) — but a card question is not a rule id, and an injected row stamped with one
    # would be bucketed under a rule the report has no denominator for.
    #
    # They are not replaced one-for-one. The registry rules that inherited their job are
    # built by `registry_recipes` from the TENANT's own facts, because a `do_not_say`
    # phrase and a `disputed` figure are tenant data and cannot be literals in `gtm_core`
    # (§R4/§R9).
    #
    # --- AIM recipes (2026-08-21) --------------------------------------------------
    #
    # Every recipe below this block mutates row HYGIENE or copy SURFACE — a broken name, a
    # banned word, a subject in title case. None of them injects a MIS-AIMED email: right
    # argument, wrong account situation. That is the defect that actually shipped to 397
    # recipients, and the golden set could not measure it, which meant `rule_lifecycle_report`
    # had no human evidence for any aim rule and the operator was never shown the class they
    # kept rejecting rows for. An instrument that cannot see the dominant failure reports a
    # clean bill on a sick patient.
    #
    # These four inject it. They mutate the ROW's research record rather than its prose, so
    # the rendered email stays word-perfect and the only thing wrong is that it is aimed at
    # the wrong account — which is exactly what makes them hard, and exactly what makes a
    # human label on them worth having.
    _mutate_row(
        "premise-unsupported",
        # The Forgeworks/Atlas/ORBIT shape: one product on one platform, under a body whose
        # next paragraph claims a multi-framework or cross-platform pain.
        lambda row: {
            **row,
            "signal_evidence": (
                "Introducing a new generative AI feature inside the company's own studio "
                "product, built to help teams move from idea to output faster."
            ),
            "signal_clause": "shipped a new AI feature inside its own studio product",
        },
    ),
    _mutate_row(
        "relation-competitor",
        # Pitching agent identity to a company that sells agent identity. The registry
        # already knew about these accounts; the row shipped anyway.
        lambda row: {
            **row,
            "category_relation": "competitor",
            "signal_evidence": (
                "The company launched an agent identity and authorization product for "
                "enterprise customers, covering registration, delegation and audit."
            ),
            "signal_clause": "launched an agent identity and authorization product",
        },
    ),
    _mutate_row(
        "relation-regulator",
        # The MAS shape: a supervisory body, researched as a prospect, pitched a commercial
        # framing of the rules it wrote itself.
        lambda row: {
            **row,
            "category_relation": "regulator",
            "signal_evidence": (
                "The authority published a supervisory framework introducing a governance "
                "checkpoint between every agent decision and its execution."
            ),
            "signal_clause": "published a supervisory framework for agent governance",
        },
    ),
    _mutate_row(
        "signal-subject-mismatch",
        # The wrong-account shape: the clause names one company, the email goes to another. Renders
        # perfectly; the reader sees a paragraph about somebody else.
        lambda row: {
            **row,
            "signal_subject": "Northwind Logistics Group",
            "signal_evidence": (
                "Northwind Logistics Group announced an expansion of its autonomous "
                "dispatch programme across three regions."
            ),
            "signal_clause": "expanded its autonomous dispatch programme",
        },
    ),
    _mutate_row(
        "signal-off-topic",
        lambda row: {**row, "signal_clause": "Opened a new regional office last quarter"},
    ),
    _mutate_row(
        "signal-stray-digit",
        lambda row: {**row, "signal_clause": "Raised $45M for its agent platform in March 2026"},
    ),
    _mutate_row(
        "signal-contradicts-pitch",
        lambda row: {
            **row,
            "signal_clause": "Issues verified agent identities for every internal service",
        },
    ),
    _mutate_row(
        "signal-agent-homonym",
        lambda row: {
            **row,
            "signal_clause": "Licensed insurance agents now cover all fifty states",
        },
    ),
    _mutate_row(
        "last-name-symbols",
        lambda row: {**row, "last": (row.get("last") or "Smith") + "\U0001f366"},
    ),
    _mutate_row(
        "company-headline",
        lambda row: {**row, "company": f"{row.get('company') or 'Acme'} | We Build Trust"},
    ),
    _mutate_row(
        "company-allcaps", lambda row: {**row, "company": (row.get("company") or "ACME").upper()}
    ),
    _mutate_row(
        "email-domain-mismatch",
        lambda row: {
            **row,
            "email": (row.get("email") or "person@x.example").split("@")[0]
            + "@totally-different-org.example",
        },
    ),
    _mutate_row("first-name-initial", lambda row: {**row, "first": (row.get("first") or "J")[0]}),
    _mutate_text(
        "word-count",
        lambda subj, body: (
            subj,
            " ".join(body.split()[:30]) + "\n\n" + body.rsplit("\n\n", 1)[-1],
        ),
    ),
    _mutate_text(
        "banned-word", lambda subj, body: (subj, body.replace("Hi ", "Wanted to reach out, hi ", 1))
    ),
    _mutate_text("em-dash", lambda subj, body: (subj, body.replace(". ", " — ", 1))),
    _mutate_text(
        "no-links",
        lambda subj, body: (
            subj,
            body.replace("?\n\nHenry", " — details at https://example.com/agents?\n\nHenry"),
        ),
    ),
    _mutate_text("subject-lowercase", lambda subj, body: (subj.title(), body)),
    _mutate_text(
        "persona-lead-mismatch",
        lambda subj, body: (
            subj,
            body.replace(
                "Henry",
                "An auditor and an examiner will ask for the attribution trail before anything "
                "else, and that is attributable to nobody today.\n\nHenry",
                1,
            ),
        ),
        donor_ok=lambda row: row.get("seat") not in ("security", None, ""),
    ),
]


def registry_recipes(registry) -> list[dict]:
    """Injection recipes for the derivation rules, built from the TENANT's own registry.

    These cannot be literals in :data:`INJECTION_RECIPES`. ``claim-status`` fires on a
    phrase a tenant's own ``claims.toml`` lists under ``do_not_say``, and ``proof-status``
    on a figure its ``proof.toml`` records as ``disputed`` — both are tenant knowledge, and
    a copy of either in ``gtm_core`` would be the de-branding breach §R4 forbids *and* stale
    the day the operator appends a phrase. So the recipe closes over the live value.

    Deterministic: the first phrase and the first disputed figure in id order, so two runs
    of the same registry build the same sheet.

    The third derivation rule, ``slot-attribution``, gets no recipe on purpose — see
    :data:`STRUCTURALLY_INVISIBLE_RULES`. A registry holding no ``do_not_say`` phrase or no
    ``disputed`` proof yields fewer than two recipes rather than a recipe that cannot fire:
    an empty list is a smaller sheet, a sham recipe is a wrong label.
    """
    out: list[dict] = []
    phrases = sorted(
        (claim.id, phrase) for claim in registry.claims.values() for phrase in claim.do_not_say
    )
    if phrases:
        phrase = phrases[0][1]
        out.append(
            _mutate_text(
                "claim-status",
                # Straight after the greeting, as its own paragraph: the rule searches the
                # whole copy, so position is free, and a paragraph of its own keeps the
                # planted sentence from changing the word count of any other one.
                lambda subject, body, _p=phrase: (
                    subject,
                    _insert_sentence(body, f"To put it plainly, {_p}.", after=0),
                ),
            )
        )
    figures = sorted(
        (p.id, f)
        for p in registry.proof.values()
        if p.figure_kind == "disputed"
        for f in _figures(p.statement)
    )
    if figures:
        figure = figures[0][1]
        out.append(
            _mutate_text(
                "proof-status",
                # Planted WITH the unit `_figures` normalised it to (`90%`, `3 hour`): since
                # 2026-09-24 the unit is half a figure's identity, so a bare numeral would
                # plant a defect the gate cannot raise — which `_Probe` refuses, loudly.
                lambda subject, body, _f=figure: (
                    subject,
                    _insert_sentence(body, f"Our own number for this is {_f}.", after=1),
                ),
            )
        )
    return out


def _row_key(row: dict) -> str:
    return hashlib.sha256(
        f"{row.get('__spec')}|{row.get('__csv')}|{(row.get('email') or '').lower()}".encode()
    ).hexdigest()
