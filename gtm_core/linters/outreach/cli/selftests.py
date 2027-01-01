"""The outreach linter self-test fixtures and runners.

Split from cli.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

from ..driver import lint_merge_render
from ..model import Touch
from ..parse import (
    DEFAULT_FIELD_LABELS,
    _load_bans,
    parse_spec,
)
from ..rules_batch import (
    lint_pack,
)
from ..rules_render import lint_merge_tags

__all__ = [
    "_tenant_ban_phrases",
    "_GOOD",
    "_SELFTEST_CASE_STUDIES",
    "_SELFTEST_STEMS",
    "_BAD",
    "_GOOD_SPEC",
    "_selftest_pack",
    "_selftest_render",
    "selftest",
]


def _tenant_ban_phrases() -> tuple[str, ...]:
    """Every phrase every profile in the tree has retired, unioned — the selftest's ban set.

    **The FR0 residue this closes (PENDING.md, 2026-09-24).** Both positive controls below
    shipped copy their own tenant had already banned — ``My hunch:``, ``My bet on the open
    piece:`` — and both went green, because ``--selftest`` was the one entry point that ran the
    gate with an EMPTY ban list. The retired phrase was therefore pinned, by a test, as the
    house pattern: anyone reading the control to learn the shape learned the retired one. A
    positive control that cannot go red for the thing the gate exists to catch is not a control.

    **Why the union rather than one tenant's file.** A literal ``profiles/<tenant>/`` path in
    this package would be a tenant token in ``tests/``, which is carved — ``debrand_check.sh
    --release`` scans exactly here and would refuse it. Reading whatever profiles the tree
    happens to hold keeps the fixture tenant-agnostic AND strictly stronger: house-pattern copy
    should be sendable for every tenant that ships beside it, so a phrase ANY of them retired is
    the wrong thing to pin. In a public cut only ``_template`` exists and the set shrinks to its
    eight entries; the selftest prints the count it loaded so "small" is never mistaken for
    "loaded".
    """
    from gtm_core.paths import resolve_profiles_root

    phrases: set[str] = set()
    for path in sorted(resolve_profiles_root().glob("*/knowledge/voice-bans.txt")):
        phrases.update(_load_bans(str(path)))
    return tuple(sorted(phrases))


# --- the two positive controls -------------------------------------------------------------
#
# Both are REGISTRY-DERIVED in shape (FR3 Task 3.5): a fenced front block declaring the `angle:`
# the body argues and one `slot_<id>:` per body slot, then five slots in order — the row's own
# signal, the claim, the seat's pain, the hedge, the proof. Each slot names where it came from,
# which is the whole question `rules_derivation` asks and the question no pre-registry body
# could answer. The ids are INVENTED: a control must not paste a tenant's claim statements out
# of `profiles/`, or the fixture becomes a second, stale copy of the registry (§R9, and the
# 2026-09-22 lesson below).
#
# Identities are fictional (`gtm_core.fictionalize`, docs/RULES.md §R9). The proof slot names no
# regulator: an earlier version of the render control named what it believed was an invented
# standards body and it was in fact a real vendor-authored spec, and that vendor is a tracked
# competitor in the tenant's own competitors.toml. The roster lint could not see it — it derives
# names from a competitor's `name`, and this was an `aliases` entry — so the rule now is that a
# control refers to an anchor by ROLE ("your market's AI governance guidance") and cites its id
# in `slot_proof`, where a reader looks it up rather than reads it.
#
# WHAT ACTUALLY HOLDS THEM CLEAN, so the next editor does not protect the wrong thing: no banned
# phrase, no time-ask, no link, at most three questions, and inside the word/sentence bands. NOT
# the hedge. `hedge-missing` retired on 2026-09-24, so "Likely" satisfies nothing — it is house
# voice, not a gate's requirement, and `HEDGE_CUES`'s one surviving reader
# (`_hedge_ngram_whitelist`) ignores a cue shorter than NGRAM_N, so it contributes no exemption
# either. Swapping it for another cue changes no verdict; adding a banned one changes every one.
#
# NOT operator-signed. These pin the SHAPE and are a regression net for it; whether the copy is
# good is a judgement code cannot make.
_GOOD = """Rules-Version: 2026-09-04

```
angle: handoff-evidence-platform
slot_signal: row.signal_evidence
slot_claim: handoff-attested
slot_pain: platform-lead
slot_hedge: voice-rules.hedge.cues
slot_proof: market-ai-governance-anchor
```

### 1. Dana Rivera · Head of Platform, Acme Robotics
**To:** jordan@meridians.example
**Subject:** agent audit trail

Hi Dana,

Acme Robotics moved twelve agents into production, each calling internal tools on its own credential.

Every one of those calls writes an audit log entry, so you can show what ran. It does not show which agent held the authority once one hands work to another.

Your customers will ask for that, and today each of them rebuilds the answer per deployment.

Your market's AI governance guidance likely puts agent accountability in its first control set, and you may have part of this already.

Want the one-pager on per-agent identity at the tool boundary?

Alex

---
"""

# Fixture tenant lists the selftest passes explicitly (the shipped defaults are empty).
_SELFTEST_CASE_STUDIES = ("exampleco",)

_SELFTEST_STEMS = ("service account with no per-call proof",)

_BAD = """Rules-Version: 2026-07-01

### 1. Jane Doe · CEO, Acme
**To:** avery@forgeworks.example
**Subject:** Quick Question About Your Platform Strategy

Hey Jane,

I hope this finds you well. Your agents share a service account with no per-call proof, so no one can tell which agent acted. ExampleCo hit the same wall last year. Worth me sending the teardown?

Best,
Jane's Friend

---
"""

#: The render control: the same five slots as ``_GOOD``, laddered across a three-touch sequence
#: so the thread-scoped rules (``thread-sentence-repeat``, ``thread-reply-prefix``) have a
#: positive control too. It replaces the two fixtures that stood here until 2026-09-24 — a
#: two-touch "good" spec and a separately-commented reference sequence — because BOTH carried
#: copy the tenant had retired (``My read``, ``My hunch``, ``Say so and I``) and both passed, the
#: FR0 residue ``_tenant_ban_phrases`` now closes. One control that goes red on a retired phrase
#: is worth more than two that cannot.
_GOOD_SPEC = """
Rules-Version: 2026-09-04

```
angle: handoff-evidence-platform
slot_signal: row.signal_evidence
slot_claim: handoff-attested
slot_pain: platform-lead
slot_hedge: voice-rules.hedge.cues
slot_proof: market-ai-governance-anchor
```

**Step 1 — Day 1** · Subject: `agent handoff evidence`
> Hi {{First Name}},
>
> Once agents at {{Company}} act on records rather than read them, the first question an
> auditor asks is which agent acted.
>
> Each call writes an audit log entry, so you can show what ran. It does not show who
> held the authority when one agent handed work to another.
>
> Your market's AI governance guidance likely puts agent accountability in its first
> control set, and you may have part of this.
>
> Want the one-page teardown of how a portable credential closes that once?
>
> Henry

**Step 2 — Day 4** (same thread, no subject)
> Hi {{First Name}},
>
> Following the note on agent authority. The gap widens the moment an agent delegates to a
> second one, because the credential that signed the call belongs to the platform and not
> to the actor.
>
> {{Company}} likely already logs the what; the piece still open is portable evidence of
> the who, carried across partners instead of rebuilt per integration.
>
> Want the crosswalk another platform used before its first enterprise security review?
>
> Henry

**Step 3 — Day 9** · Subject: `closing the identity loop`
> Hi {{First Name}},
>
> Last one from me. A portable credential is issued once and verified by whoever receives
> the call, so the evidence travels with the agent rather than with your platform.
>
> If you carry that per integration today, the cost grows with every partner you add. If
> you do not carry it yet, the first customer security review sets the date.
>
> Want the reference architecture, or should I leave it here?
>
> Henry
"""


def _selftest_pack() -> int:
    bans = _tenant_ban_phrases()
    good = lint_pack(_GOOD, extra_bans=bans)
    good_errors = [x for x in good if x.level == "ERROR"]
    bad = lint_pack(
        _BAD,
        extra_bans=bans,
        case_studies=_SELFTEST_CASE_STUDIES,
        banned_stems=_SELFTEST_STEMS,
    )
    bad_rules = {x.rule for x in bad}
    expect = {
        "rules-version-stale",
        "subject-length",
        "greeting",
        "sign-off",
        "banned-word",
        "banned-stem",
        "named-case-study",
    }
    ok = not good_errors and expect.issubset(bad_rules)
    print(f"selftest: {len(bans)} tenant ban phrase(s) loaded")
    print(
        f"selftest: good-pack errors={len(good_errors)} (want 0); bad-pack rules hit={sorted(bad_rules)}"
    )
    if not ok:
        for x in good_errors:
            print("  unexpected:", x)
        print("  missing:", expect - bad_rules)
    return 0 if ok else 1


def _selftest_render() -> int:
    bans = _tenant_ban_phrases()
    touches = parse_spec(_GOOD_SPEC)
    assert len(touches) == 3, f"expected 3 touches, got {len(touches)}"
    assert touches[0].subject == "agent handoff evidence"
    assert touches[1].subject == ""
    assert touches[2].subject == "closing the identity loop"
    assert touches[0].day == 1 and touches[1].day == 4 and touches[2].day == 9

    good = {
        "first": "Chris",
        "last": "Renner",
        "email": "chris@cascade.example",
        "company": "Cascade",
        "company_domain": "cascade.example",
        "title": "CISO",
    }
    v, stats = lint_merge_render(
        touches, [good], signoff="Henry", extra_bans=bans, spec_text=_GOOD_SPEC
    )
    assert stats["renders"] == 3
    assert not [x for x in v if x.level == "ERROR"], [str(x) for x in v]

    # The two real 2026-07-28 defects must both be ERRORs.
    emoji = dict(good, first="\U0001f366", email="marcus@summitline.example")
    v, _ = lint_merge_render([touches[0]], [emoji], signoff="Henry")
    assert any(x.rule == "first-name-unrenderable" for x in v if x.level == "ERROR")

    headline = dict(good, company="DevTrial | We Build Tests", email="arjun@devtrial.example")
    v, _ = lint_merge_render([touches[0]], [headline], signoff="Henry")
    assert any(x.rule == "company-headline" for x in v if x.level == "ERROR")

    # A wrong field label is caught before the provider 400s.
    bad_tag = Touch(1, 1, "subject here", "Hi {{First Name}},\n\n{{Company Domain Name}}\n\nHenry")
    v = lint_merge_tags([bad_tag], DEFAULT_FIELD_LABELS)
    assert any(x.rule == "unknown-merge-tag" for x in v), [str(x) for x in v]

    print("selftest OK")
    return 0


def selftest() -> int:
    """Both positive controls. One non-zero verdict fails the whole selftest."""
    return _selftest_pack() or _selftest_render()
