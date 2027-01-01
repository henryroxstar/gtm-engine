"""gating.toml policy loading, validation and the process-wide policy cache.

Split from gating.py (PRD-101 PI-R4.1 Batch 6.10a); code moved verbatim.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from ..capabilities import Entitlement
from ..tiers import Tier

__all__ = [
    "_POLICY_PATH",
    "_TIER_DEFAULT_KEY",
    "_VALID_ENTITLEMENTS",
    "_VALID_TIER_KEYS",
    "_VALID_OSS",
    "_KNOWN_SKILL_OVERRIDE_KEYS",
    "_KNOWN_GRAPH_OVERRIDE_KEYS",
    "_KNOWN_CARVE_KEYS",
    "GatingPolicyError",
    "GatingPolicy",
    "_validate_entitlement",
    "load_policy",
    "_validate_carve_section",
    "_policy_cache",
    "_policy",
    "reset_policy_cache",
]


# gating.toml sits beside the pre-split gating.py, i.e. in gtm_core/ — one level above
# this submodule's package directory (PI-R4.1 Batch 6.10a split).
_POLICY_PATH = Path(__file__).parent.parent / "gating.toml"

_TIER_DEFAULT_KEY = {
    Tier.CORE: "core",
    Tier.PIPELINE: "pipeline",
    Tier.PRODUCTION: "production",
}

_VALID_ENTITLEMENTS = frozenset(e.value for e in Entitlement if e is not Entitlement.NONE)

_VALID_TIER_KEYS = frozenset(_TIER_DEFAULT_KEY.values())

_VALID_OSS = frozenset({"public", "private"})

_KNOWN_SKILL_OVERRIDE_KEYS = frozenset({"min_entitlement", "oss", "reason"})

_KNOWN_GRAPH_OVERRIDE_KEYS = frozenset({"min_entitlement", "reason"})

_KNOWN_CARVE_KEYS = frozenset(
    {"stub_bearing_graphs", "exclude_mechanics", "exclude_tests", "reason"}
)


class GatingPolicyError(ValueError):
    """Malformed gating.toml, or a resolution that violates its own floor rule.

    Mirrors ``gtm_core.packs.loader.PackValidationError``'s shape (a named ``.rule``
    plus message) so both fail-closed families read the same way at a call site.
    """

    def __init__(self, rule: str, message: str) -> None:
        self.rule = rule
        super().__init__(f"[{rule}] {message}")


@dataclass(frozen=True)
class GatingPolicy:
    defaults: dict[str, str]  # Tier value -> min_entitlement
    oss_private_tiers: frozenset[str]  # Tier values that default to a private carve stub
    skill_overrides: dict[str, dict]  # skill name -> {min_entitlement?, oss?, reason}
    graph_overrides: dict[str, dict]  # "<pack>/<variant-glob>" -> {min_entitlement, reason}
    # "<pack>/<variant>" entries allowed to ship a stubbed node. Defaults to EMPTY so a
    # policy that declares nothing fails closed on the first stub-bearing graph rather
    # than grandfathering it in.
    carve_stub_bearing_graphs: frozenset[str] = frozenset()
    # High-value python mechanics that must not ship to OSS.
    carve_exclude_mechanics: frozenset[str] = frozenset()
    # Tests, fixtures and test directories withheld from OSS distribution.
    carve_exclude_tests: tuple[str, ...] = ()


def _validate_entitlement(value: object, where: str) -> str:
    if not isinstance(value, str) or value not in _VALID_ENTITLEMENTS:
        raise GatingPolicyError(
            "unknown_entitlement",
            f"{where}: {value!r} is not a valid entitlement ({sorted(_VALID_ENTITLEMENTS)})",
        )
    return value


def load_policy(path: Path | None = None) -> GatingPolicy:
    """Load and fail-closed-validate ``gating.toml``.

    Raises :class:`GatingPolicyError` on: a missing/unknown default tier, an unknown
    entitlement value anywhere, an unrecognised override key, or an override with no
    ``reason`` (an override without a stated rationale is the thing that goes stale —
    the same reasoning tenant.py's ``_KNOWN_OVERRIDE_KEYS`` comment gives for rejecting
    unrecognised keys outright rather than silently ignoring them).
    """
    path = path or _POLICY_PATH
    with Path(path).open("rb") as f:
        raw = tomllib.load(f)

    defaults_raw = raw.get("defaults", {})
    defaults = {}
    for tier_key in ("core", "pipeline", "production"):
        if tier_key not in defaults_raw:
            raise GatingPolicyError("missing_default", f"[defaults] is missing {tier_key!r}")
        defaults[tier_key] = _validate_entitlement(defaults_raw[tier_key], f"[defaults].{tier_key}")
    oss_private_tiers_raw = defaults_raw.get("oss_private_tiers", ["production"])
    unknown_tiers = set(oss_private_tiers_raw) - _VALID_TIER_KEYS
    if unknown_tiers:
        raise GatingPolicyError(
            "unknown_tier",
            f"[defaults].oss_private_tiers: unknown tier(s) {sorted(unknown_tiers)} — only "
            f"{sorted(_VALID_TIER_KEYS)} are recognised",
        )
    oss_private_tiers = frozenset(oss_private_tiers_raw)

    skill_overrides: dict[str, dict] = {}
    for name, entry in raw.get("skills", {}).items():
        unknown = set(entry) - _KNOWN_SKILL_OVERRIDE_KEYS
        if unknown:
            raise GatingPolicyError(
                "unknown_key",
                f"[skills.{name}]: unknown key(s) {sorted(unknown)} — only "
                f"{sorted(_KNOWN_SKILL_OVERRIDE_KEYS)} are recognised",
            )
        if not str(entry.get("reason", "")).strip():
            raise GatingPolicyError(
                "missing_reason", f"[skills.{name}]: an override must carry a 'reason'"
            )
        if "min_entitlement" in entry:
            _validate_entitlement(entry["min_entitlement"], f"[skills.{name}].min_entitlement")
        if "oss" in entry and entry["oss"] not in _VALID_OSS:
            raise GatingPolicyError(
                "unknown_oss", f"[skills.{name}].oss={entry['oss']!r} not in {sorted(_VALID_OSS)}"
            )
        skill_overrides[name] = entry

    graph_overrides: dict[str, dict] = {}
    for pattern, entry in raw.get("graphs", {}).items():
        unknown = set(entry) - _KNOWN_GRAPH_OVERRIDE_KEYS
        if unknown:
            raise GatingPolicyError(
                "unknown_key",
                f'[graphs."{pattern}"]: unknown key(s) {sorted(unknown)} — only '
                f"{sorted(_KNOWN_GRAPH_OVERRIDE_KEYS)} are recognised",
            )
        if not str(entry.get("reason", "")).strip():
            raise GatingPolicyError(
                "missing_reason", f"[graphs.\"{pattern}\"]: an override must carry a 'reason'"
            )
        if "min_entitlement" not in entry:
            raise GatingPolicyError(
                "missing_min_entitlement", f'[graphs."{pattern}"] must declare min_entitlement'
            )
        _validate_entitlement(entry["min_entitlement"], f'[graphs."{pattern}"].min_entitlement')
        graph_overrides[pattern] = entry

    stub_bearing, exclude_mechanics, exclude_tests = _validate_carve_section(
        raw.get("carve", {}), Path(path).resolve().parents[1]
    )

    return GatingPolicy(
        defaults=defaults,
        oss_private_tiers=oss_private_tiers,
        skill_overrides=skill_overrides,
        graph_overrides=graph_overrides,
        carve_stub_bearing_graphs=stub_bearing,
        carve_exclude_mechanics=exclude_mechanics,
        carve_exclude_tests=exclude_tests,
    )


def _validate_carve_section(
    carve_raw: dict, repo_root: Path
) -> tuple[frozenset[str], frozenset[str], tuple[str, ...]]:
    unknown = set(carve_raw) - _KNOWN_CARVE_KEYS
    if unknown:
        raise GatingPolicyError(
            "unknown_key",
            f"[carve]: unknown key(s) {sorted(unknown)} — only "
            f"{sorted(_KNOWN_CARVE_KEYS)} are recognised",
        )
    if "stub_bearing_graphs" in carve_raw and not str(carve_raw.get("reason", "")).strip():
        raise GatingPolicyError(
            "missing_reason", "[carve]: stub_bearing_graphs must carry a 'reason'"
        )
    stub_bearing_raw = carve_raw.get("stub_bearing_graphs", [])
    if not isinstance(stub_bearing_raw, list) or not all(
        isinstance(x, str) for x in stub_bearing_raw
    ):
        raise GatingPolicyError(
            "malformed_carve",
            "[carve].stub_bearing_graphs must be a list of '<pack>/<variant>' strings",
        )

    exclude_mechanics_raw = carve_raw.get("exclude_mechanics", [])
    if not isinstance(exclude_mechanics_raw, list) or not all(
        isinstance(x, str) for x in exclude_mechanics_raw
    ):
        raise GatingPolicyError(
            "malformed_carve",
            "[carve].exclude_mechanics must be a list of strings",
        )

    exclude_tests_raw = carve_raw.get("exclude_tests", [])
    if not isinstance(exclude_tests_raw, list) or not all(
        isinstance(x, str) for x in exclude_tests_raw
    ):
        raise GatingPolicyError(
            "malformed_carve",
            "[carve].exclude_tests must be a list of strings",
        )
    for entry in exclude_tests_raw:
        if not entry.startswith("tests/"):
            raise GatingPolicyError(
                "malformed_carve",
                f"[carve].exclude_tests entry {entry!r} must start with 'tests/'",
            )
        if entry.endswith("/") or "/../" in entry or entry.startswith("/"):
            raise GatingPolicyError(
                "malformed_carve",
                f"[carve].exclude_tests entry {entry!r} has invalid format",
            )
        target = repo_root.joinpath(entry)
        if (
            repo_root.joinpath("scripts", "oss-export.sh").exists()
            and repo_root.joinpath("tests").is_dir()
            and not target.exists()
        ):
            raise GatingPolicyError(
                "malformed_carve",
                f"[carve].exclude_tests entry {entry!r} does not exist on disk at {target}",
            )

    return (
        frozenset(stub_bearing_raw),
        frozenset(exclude_mechanics_raw),
        tuple(exclude_tests_raw),
    )


_policy_cache: GatingPolicy | None = None


def _policy() -> GatingPolicy:
    global _policy_cache
    if _policy_cache is None:
        _policy_cache = load_policy()
    return _policy_cache


def reset_policy_cache() -> None:
    """Test-only: clear the module-level cache so a test can point ``load_policy()``
    at a fixture file and have every unqualified call in this module see it."""
    global _policy_cache
    _policy_cache = None
