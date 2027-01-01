"""The committed sub-processor list — generated, never hand-maintained (`GE-R17`, PRD-081).

A sub-processor list is a GDPR Art. 28 artefact: a processor must be able to name who else
receives the data it processes on a tenant's behalf. Hand-maintained, such a list rots the first
time somebody wires a provider; so this module *derives* it, and
``tests/contracts/test_subprocessor_list.py`` fails if the committed rendering drifts or if any
source grows a name nobody classified:

1. :mod:`gtm_core.provider_registry` — every MCP provider the brain can be handed
   (:func:`~gtm_core.provider_registry.known_servers`: the priced entries plus the key-bearing
   servers that have no metered unit).
2. The key-bearing entries of ``deploy/docker-compose.yml`` — every credential-named environment
   variable the stack forwards, which is where a vendor with no registry slug (the sequencer
   vendors, object storage, push, telemetry) shows up.
3. The engine's registered non-MCP egress set — every file-level module on the §R6 raw-egress
   allowlist (``.semgrep/gtm-invariants.yml``; the reasons are in ``docs/RULES.md`` §R6 and
   ``CLAUDE.md``'s egress section, and ``tests/contracts/test_overlay_egress_contract.py``
   derives the same list the same way).

**Source 3 deliberately exceeds `GE-R17`'s literal two-source scope, and that is the decision
this module records.** Sources 1 and 2 cannot see a vendor that has no registry slug *and* no
credential in this deployment's compose, and several such vendors exist: the upload path reaches
them with TENANT MEDIA, the dataset path with prospect rows, the booking and hiring-signal polls
with the queries a run makes. An Art. 28 list that omits a processor holding a tenant's
recordings is materially wrong as an artefact, which is worth more than literal scope fidelity.
The rendered file states the widening, names which vendors only this source reaches (derived,
§R14) and names the gaps three sources still do not close — including the infrastructure layer,
which no code-derived source can reach at all.

Each name is classified exactly once in :mod:`gtm_core.processor_tables`, as either a vendor
(a sub-processor) or, with a stated reason, not one. An unclassified name raises
:class:`UnclassifiedProcessor` rather than rendering a list that quietly omits a recipient.

**§R9.** The rows name VENDOR companies, which is the whole point of the artefact. No tenant,
customer, account or person belongs here, and nothing in this module reads ``profiles/`` or
``content/``. Vendor terms and the privacy-page text are not checkable from the repo (`GE-R17`),
and neither is the destination of an operator-configured URL; rows say so where it applies
rather than guessing.

Regenerate with ``uv run python -m gtm_core.subprocessors generate``; ``check`` reports drift.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from . import provider_registry
from .paths import find_repo_root
from .processor_tables import (
    COMPOSE_PROCESSORS,
    EGRESS_PROCESSORS,
    PROVIDER_PROCESSORS,
    Processor,
)

REPO_ROOT = find_repo_root()

#: Every path is repo-relative so the generator, the test and the doc header agree on one string.
COMPOSE_PATH = "deploy/docker-compose.yml"
EGRESS_REGISTRY_PATH = ".semgrep/gtm-invariants.yml"
RENDERED_PATH = "docs/subprocessors.md"
TABLES_MODULE = "gtm_core/processor_tables.py"

#: A compose variable whose NAME ends in one of these must be classified. The suffixes are
#: deliberately broad: the scan decides what must be *classified*, never what counts as a vendor.
_KEY_BEARING_SUFFIXES = (
    "_API_KEY",
    "_API_SECRET",
    "_SECRET",
    "_TOKEN",
    "_KEY",
    # 2026-12-01 PRD-109 FS-R2: a PLURAL credential list is just as key-bearing as a single one —
    # ANTHROPIC_FALLBACK_API_KEYS forwards spare Claude keys to the worker, and an Art. 28 list that
    # missed it because of a trailing "S" would be missing a credential exactly as the generator is
    # meant to make impossible. Matched separately because the regex is end-anchored.
    "_KEYS",
    "_KEY_ID",
    "_KEK",
    "_PASSWORD",
    "_PAT",
    "_DSN",
    "_CREDENTIALS",
    "_SERVICE_ACCOUNT_JSON",
)
_KEY_BEARING = re.compile("({})$".format("|".join(_KEY_BEARING_SUFFIXES)))
#: Both an env key (``FOO_API_KEY: ...``) and an interpolation (``${FOO_API_KEY}``) count: the
#: tunnel credential only ever appears as the second, inside a ``command:`` line.
_COMPOSE_VAR = re.compile(r"^\s{4,}([A-Z][A-Z0-9_]*):\s", re.M)
_COMPOSE_REF = re.compile(r"\$\{([A-Z][A-Z0-9_]*)")

#: The §R6 rule whose ``paths.exclude`` list IS the machine-readable registry of deliberate
#: egress. Same rule id, same block slice and same entry pattern as
#: ``tests/contracts/test_overlay_egress_contract.py``, which holds ``CLAUDE.md`` to the same
#: list — one registry, two readers, and a leg below asserts the two derivations agree.
R6_RULE_ID = "gtm-no-raw-egress-in-brain"
_R6_NEXT_RULE = re.compile(r"\n\s*- id: ")
#: File-level (non-glob) entries only. A glob entry is an MCP worker DIRECTORY, and every MCP
#: worker is already a row in source 1 or source 2.
_EGRESS_FILE = re.compile(r'-\s*"(/[^"*]+\.py)"')


class UnclassifiedProcessor(ValueError):
    """A provider, credential or egress module nobody classified. The list refuses to render."""

    code = "subprocessor_unclassified"


class ComposeUnavailable(FileNotFoundError):
    """``deploy/docker-compose.yml`` is absent — a public cut does not carry it."""

    code = "subprocessor_compose_absent"


class EgressRegistryUnavailable(FileNotFoundError):
    """The §R6 rule is not where this module expects it — moved, renamed, or the file is gone."""

    code = "subprocessor_egress_registry_absent"


def key_bearing_compose_vars(compose_text: str | None = None) -> set[str]:
    """Every credential-named variable ``deploy/docker-compose.yml`` forwards.

    Raises :class:`ComposeUnavailable` when that file is absent, which is the normal state of a
    public cut (``deploy/`` never ships). The list describes the HOSTED deployment, so there is
    nothing honest to render without it.
    """
    if compose_text is None:
        source = REPO_ROOT / COMPOSE_PATH
        if not source.is_file():
            raise ComposeUnavailable(
                f"{COMPOSE_PATH} is absent, so the key-bearing credentials cannot be derived. "
                "This is expected outside the private tree; the sub-processor list describes the "
                "hosted deployment."
            )
        compose_text = source.read_text()
    text = compose_text
    found = set(_COMPOSE_VAR.findall(text)) | set(_COMPOSE_REF.findall(text))
    return {name for name in found if _KEY_BEARING.search(name)}


def registered_egress_modules(registry_text: str | None = None) -> set[str]:
    """Every file-level module on the §R6 raw-egress allowlist — the third derivation source.

    Raises :class:`EgressRegistryUnavailable` rather than rendering an artefact that silently
    drops a whole source, which is what an empty list would be.
    """
    if registry_text is None:
        source = REPO_ROOT / EGRESS_REGISTRY_PATH
        if not source.is_file():
            raise EgressRegistryUnavailable(
                f"{EGRESS_REGISTRY_PATH} is absent, so the registered egress set cannot be derived."
            )
        registry_text = source.read_text(encoding="utf-8")
    start = registry_text.find(f"id: {R6_RULE_ID}")
    if start == -1:
        raise EgressRegistryUnavailable(
            f"{R6_RULE_ID} is not in {EGRESS_REGISTRY_PATH} — renamed? Update this module and "
            "tests/contracts/test_overlay_egress_contract.py together."
        )
    rest = registry_text[start:]
    nxt = _R6_NEXT_RULE.search(rest)
    block = rest[: nxt.start()] if nxt else rest
    modules = {entry.lstrip("/") for entry in _EGRESS_FILE.findall(block)}
    if not modules:
        raise EgressRegistryUnavailable(
            f"the {R6_RULE_ID} exclude list in {EGRESS_REGISTRY_PATH} holds no file-level entry — "
            "an empty third source would drop every non-MCP recipient from the list."
        )
    return modules


def _classify(names: set[str], table: dict[str, Processor], source: str) -> None:
    missing = sorted(names - set(table))
    if missing:
        raise UnclassifiedProcessor(
            f"{source} names {', '.join(missing)}, which nothing in {TABLES_MODULE} classifies. "
            "Add each one to the table (as a vendor, or as 'not a sub-processor' with a reason) "
            f"and regenerate {RENDERED_PATH}."
        )


def _row(name: str, proc: Processor) -> str:
    return f"| `{name}` | {proc.vendor or '—'} | {proc.receives} |"


def render(
    *,
    providers: list[str] | None = None,
    compose_text: str | None = None,
    registry_text: str | None = None,
) -> str:
    """The whole committed artefact, derived from all three sources. Deterministic."""
    provider_names = set(providers if providers is not None else provider_registry.known_servers())
    compose_names = key_bearing_compose_vars(compose_text)
    egress_modules = registered_egress_modules(registry_text)
    sources = (
        (provider_names, PROVIDER_PROCESSORS, "the provider registry"),
        (compose_names, COMPOSE_PROCESSORS, COMPOSE_PATH),
        (egress_modules, EGRESS_PROCESSORS, f"the §R6 egress allowlist in {EGRESS_REGISTRY_PATH}"),
    )
    for names, table, label in sources:
        _classify(names, table, label)

    def _vendors_of(selected: tuple[tuple[set[str], dict[str, Processor], str], ...]) -> set[str]:
        return {v for names, table, _ in selected for name in names for v in table[name].vendors()}

    vendors = sorted(_vendors_of(sources), key=str.lower)
    # The vendors the third source is the ONLY route to — the derived measure of what the two
    #: `GE-R17` sources miss, and the whole justification for widening (§R14: never typed).
    third_only = sorted(_vendors_of(sources[2:]) - _vendors_of(sources[:2]), key=str.lower)
    out: list[str] = [
        "<!-- GENERATED — DO NOT EDIT. The Art. 28 sub-processor list, derived from\n"
        f"     gtm_core/provider_registry.py, the key-bearing entries of {COMPOSE_PATH},\n"
        f"     and the §R6 registered-egress allowlist in {EGRESS_REGISTRY_PATH}.\n"
        "     Regenerate: `uv run python -m gtm_core.subprocessors generate`.\n"
        "     CI (tests/contracts/test_subprocessor_list.py) fails if this drifts. -->",
        "",
        "# Sub-processors",
        "",
        "The third parties that process a tenant's data on the tenant's behalf when gtm-engine "
        "runs. Generated from three sources — the provider registry "
        "(`gtm_core/provider_registry.py`), the key-bearing environment entries the deployment "
        f"forwards (`{COMPOSE_PATH}`), and the engine's registered non-MCP egress set "
        f"(`{EGRESS_REGISTRY_PATH}`) — so a recipient added to any of them cannot escape this "
        "list: the generator refuses to render until the new name is classified, and the "
        "contract test fails until this file is regenerated.",
        "",
        f"**{len(vendors)} vendors**, reached through {len(provider_names)} registry providers, "
        f"{len(compose_names)} key-bearing deployment credentials and {len(egress_modules)} "
        "registered non-MCP egress modules.",
        "",
        "Every vendor below is conditional on its credential being set: an unset key means the "
        "provider is not wired on that deployment and receives nothing. A provider marked "
        "BYOK-mandatory runs on the tenant's own vendor account, never a shared one.",
        "",
        "## Vendors",
        "",
        *(f"- {vendor}" for vendor in vendors),
        "",
        "## Registry providers",
        "",
        "Every provider the brain can be handed, from "
        "`gtm_core.provider_registry.known_servers()`.",
        "",
        "| Provider | Vendor | What it receives |",
        "|---|---|---|",
        *(_row(name, PROVIDER_PROCESSORS[name]) for name in sorted(provider_names)),
        "",
        "## Key-bearing deployment credentials",
        "",
        f"Every credential-named variable `{COMPOSE_PATH}` forwards. A row with no vendor is the "
        "operator's own infrastructure or one of the engine's own shared secrets, not a "
        "sub-processor.",
        "",
        "| Variable | Vendor | What it reaches |",
        "|---|---|---|",
        *(_row(name, COMPOSE_PROCESSORS[name]) for name in sorted(compose_names)),
        "",
        "## Registered non-MCP egress modules",
        "",
        "Every file-level module on the §R6 raw-egress allowlist (the `paths.exclude` list of "
        f"`{R6_RULE_ID}` in `{EGRESS_REGISTRY_PATH}`); the reasons each one exists are in "
        "`docs/RULES.md` §R6, `CLAUDE.md`'s egress section and the security self-assessment. "
        "**This source goes beyond the two `GE-R17` names, deliberately.** Neither of those two "
        "can see a vendor that has no registry slug *and* no credential in this deployment's "
        f"compose, and {len(third_only)} vendors below are reachable through no other source "
        f"({', '.join(third_only)}) — including the pre-signed upload path, which sends **tenant "
        "media**. An Art. 28 artefact that omits a processor holding a tenant's recordings is "
        "wrong, so the derivation was widened rather than the gap footnoted. A row with no "
        "vendor is the operator's own infrastructure or a read that sends nothing out.",
        "",
        "| Module | Vendor | What tenant data reaches it |",
        "|---|---|---|",
        *(_row(name, EGRESS_PROCESSORS[name]) for name in sorted(egress_modules)),
        "",
        "## What this file cannot tell you",
        "",
        "- **Vendor terms and the privacy-page text are not derivable from the repo** "
        "(`GE-R17`). Each vendor's own DPA, sub-processor list and retention terms are tracked "
        "outside this repo.",
        "- **An operator-configured URL has no vendor in the repo.** The publish and reply relays, "
        "the motion-renderer sidecar, the external identity provider and the news database are "
        "addresses an operator sets; the repo pins no default, so no vendor name can be derived "
        "for them.",
        "- **Three sources, and still not a proof of completeness.** The third source is the "
        "*exclusion* list of an import-pattern rule, so a module is registered there because "
        "somebody added it, not because the rule forced them to. Two gaps follow. (1) A vendor "
        "reached through a client library the rule does not pattern-match, or through a "
        "subprocess, is listed only by that voluntary entry — `gtm_core/r2_client.py` reaches "
        "Cloudflare R2 through `boto3` and imports none of the modules the rule pattern-matches. "
        "(2) The MCP worker *directories* on the same allowlist are glob entries, which this "
        "derivation does not parse, because every MCP worker is already a row in one of the first "
        "two sources — a future worker whose vendor has neither a registry slug nor a compose "
        "credential would be invisible to all three. Closing either gap means deriving from what "
        "the code calls, not from an allowlist.",
        "- **The infrastructure layer sits below every source here.** A derivation keyed on "
        "provider slugs, credential names and egress modules cannot see a processor the engine "
        "never calls and holds no key for: the host the containers and their volumes run on, the "
        "managed store the platform environment is injected from, and any backup or snapshot "
        "destination. Each is an Art. 28 sub-processor — tenant data is at rest on it — and each "
        "is an operator deployment fact, not a code fact. They belong on the operator's own "
        "record alongside the vendor DPAs; typing them into a generated file is the rot this "
        "generator exists to avoid.",
        "- **This list names recipients, not volumes.** What a given run actually sends depends on "
        "which providers that workspace has wired.",
        "",
    ]
    return "\n".join(out)


def check() -> list[str]:
    """``[]`` when the committed file matches a fresh render, else one drift line."""
    target = REPO_ROOT / RENDERED_PATH
    if not target.is_file():
        return [
            f"{RENDERED_PATH} is missing; run `uv run python -m gtm_core.subprocessors generate`"
        ]
    fresh = render()
    if target.read_text() != fresh:
        return [f"{RENDERED_PATH} drifted; run `uv run python -m gtm_core.subprocessors generate`"]
    return []


def generate() -> Path:
    target = REPO_ROOT / RENDERED_PATH
    target.write_text(render())
    return target


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    command = args[0] if args else "check"
    if command == "generate":
        print(f"wrote {generate().relative_to(REPO_ROOT)}")
        return 0
    if command == "check":
        problems = check()
        for line in problems:
            print(line, file=sys.stderr)
        return 1 if problems else 0
    print("usage: python -m gtm_core.subprocessors [generate|check]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
