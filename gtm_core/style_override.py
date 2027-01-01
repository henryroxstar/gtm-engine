"""Run-scoped style override module and CLI (PRD 2026-10-21 video remix lane).

A remix run may depart from the brand kit, but only with human permission, for one run.
The lane asks at the plan gate, names exactly which kit rules it departs from, and the
approval covers that run and nothing else.

Strictly bound to:
- run_id
- reference video sha256
- plan card sha256
- human approved_by
- closed departure allowlist
- kill switch: GTM_STYLE_OVERRIDE_ENABLED=1
- approval seal: HMAC keyed by GTM_GATE_SECRET or GTM_OVERRIDE_SECRET; the agent is denied
  ``approve`` (a person approves at the plan gate, which calls :func:`approve_for_run`)
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import minischema
from .confine import ConfinementError, confined_output_path
from .ledgers import Ledgers
from .paths import _safe_segment, resolve_content_root

ENV_ENABLED = "GTM_STYLE_OVERRIDE_ENABLED"
FILENAME = "style-override.json"

CLOSED_DEPARTURES: frozenset[str] = frozenset(
    {
        "imagery.style",
        "imagery.negative",
        "palette",
        "typography",
        "shot_mix.presenter_share",
        "shot_mix.screen_shot",
    }
)
CLOSED_RIGHTS: frozenset[str] = frozenset({"own", "licensed"})
CLOSED_STATUSES: frozenset[str] = frozenset({"requested", "approved"})

STYLE_OVERRIDE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["run_id", "slug", "reference", "departures", "plan_sha256", "status"],
    "properties": {
        "run_id": {"type": "string", "minLength": 1},
        "slug": {"type": "string", "minLength": 1},
        "profile": {"type": "string", "minLength": 1},
        "reference": {
            "type": "object",
            "required": ["path", "sha256", "rights"],
            "properties": {
                "path": {"type": "string", "minLength": 1},
                "sha256": {"type": "string", "minLength": 64, "maxLength": 64},
                "rights": {"type": "string", "enum": ["own", "licensed"]},
            },
            "additionalProperties": False,
        },
        "departures": {"type": "object", "additionalProperties": True},
        "forbidden_names": {"type": "array", "items": {"type": "string"}},
        "plan_sha256": {"type": "string", "minLength": 64, "maxLength": 64},
        "status": {"type": "string", "enum": ["requested", "approved"]},
        "requested_at": {"type": "string"},
        "approved_by": {"type": ["string", "null"]},
        "approved_at": {"type": ["string", "null"]},
        "approval_seal": {"type": ["string", "null"]},
    },
    "additionalProperties": False,
}


class OverrideError(RuntimeError):
    """Refusal or validation failure for a style override."""


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def is_enabled() -> bool:
    val = os.getenv(ENV_ENABLED, "").strip().lower()
    return val in ("1", "true", "yes")


def compute_sha256(src: Path | str | bytes) -> str:
    if isinstance(src, bytes):
        return hashlib.sha256(src).hexdigest()
    path = Path(src)
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _get_seal_key() -> bytes:
    """The seal's HMAC key, read only from GTM_GATE_SECRET or GTM_OVERRIDE_SECRET (C30, BL-R7 part 3).

    No key, no seal: approve and admit refuse. A former fallback constant in this file made the seal
    computable from the source, so a record the brain wrote for itself passed :func:`admit`. The tenant
    scrub blanks both names, so the seal is made and checked in a server process only; nothing reads
    the key at boot, so a stack with the feature off starts without it.
    """
    for name in ("GTM_GATE_SECRET", "GTM_OVERRIDE_SECRET"):
        if (val := os.getenv(name)) and val.strip():  # blank, as the scrub leaves it, is unset
            return val.encode("utf-8")
    raise OverrideError("no style-override seal key: set GTM_GATE_SECRET or GTM_OVERRIDE_SECRET")


def _compute_seal(doc: dict[str, Any]) -> str:
    dep_s = json.dumps(doc.get("departures", {}), sort_keys=True)
    forb_s = json.dumps(doc.get("forbidden_names", []), sort_keys=True)
    ref_sha = doc.get("reference", {}).get("sha256")
    payload = f"{doc.get('profile', '')}:{doc.get('run_id')}:{doc.get('plan_sha256')}:{ref_sha}:{doc.get('approved_by')}:{doc.get('approved_at')}:{dep_s}:{forb_s}"
    return hmac.new(_get_seal_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def override_dir(slug: str, *, profile: str, content_root: Path | None = None) -> Path:
    root = content_root or resolve_content_root()
    return (
        root / _safe_segment(profile, "profile") / "video" / "remix" / _safe_segment(slug, "slug")
    )


def override_path(slug: str, *, profile: str, content_root: Path | None = None) -> Path:
    return override_dir(slug, profile=profile, content_root=content_root) / FILENAME


def _record_history(
    profile: str, event: dict[str, Any], *, content_root: Path | None = None
) -> None:
    from types import SimpleNamespace

    root = content_root or resolve_content_root()
    cfg = SimpleNamespace(content_root=root)
    led = Ledgers(cfg, profile)
    led.append_history(event)


def request(
    slug: str,
    *,
    run_id: str,
    reference_path: Path | str,
    rights: str,
    departures: dict[str, Any],
    plan_path: Path | str | None = None,
    plan_bytes: bytes | None = None,
    forbidden_names: list[str] | None = None,
    profile: str,
    content_root: Path | None = None,
) -> Path:
    """Write content/<tenant>/video/remix/<slug>/style-override.json with status='requested'."""
    if not run_id or not run_id.strip():
        raise OverrideError("run_id is required")
    if rights not in CLOSED_RIGHTS:
        raise OverrideError(f"rights must be in {sorted(CLOSED_RIGHTS)}, got {rights!r}")

    if not departures:
        raise OverrideError(
            "departures must be a non-empty dict containing at least one brand departure"
        )

    illegal = set(departures.keys()) - CLOSED_DEPARTURES
    if illegal:
        raise OverrideError(
            f"departure keys outside closed allowlist: {sorted(illegal)}. "
            f"Allowed keys: {sorted(CLOSED_DEPARTURES)}"
        )

    ref_p = Path(reference_path)
    if not ref_p.is_file():
        raise OverrideError(f"reference file not found: {ref_p}")
    ref_sha = compute_sha256(ref_p)

    if plan_bytes is not None:
        p_sha = compute_sha256(plan_bytes)
    elif plan_path is not None:
        p_file = Path(plan_path)
        if not p_file.is_file():
            raise OverrideError(f"plan file not found: {p_file}")
        p_sha = compute_sha256(p_file)
    else:
        raise OverrideError("either plan_path or plan_bytes is required")

    out = override_path(slug, profile=profile, content_root=content_root)
    confined = confined_output_path(out, content_root=(content_root or resolve_content_root()))

    doc: dict[str, Any] = {
        "run_id": run_id.strip(),
        "slug": slug.strip(),
        "profile": profile,
        "reference": {
            "path": str(ref_p),
            "sha256": ref_sha,
            "rights": rights,
        },
        "departures": departures,
        "forbidden_names": list(dict.fromkeys(forbidden_names or [])),
        "plan_sha256": p_sha,
        "status": "requested",
        "requested_at": _utc_now_iso(),
        "approved_by": None,
        "approved_at": None,
        "approval_seal": None,
    }

    errs = minischema.validate(doc, STYLE_OVERRIDE_SCHEMA)
    if errs:
        raise OverrideError(f"invalid style-override record: {errs}")

    confined.parent.mkdir(parents=True, exist_ok=True)
    tmp_p = confined.with_suffix(".tmp")
    tmp_p.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    tmp_p.replace(confined)

    _record_history(
        profile,
        {
            "event": "style_override_requested",
            "run_id": run_id,
            "slug": slug,
            "departures": list(departures.keys()),
            "reference_sha256": ref_sha,
            "ts": _utc_now_iso(),
        },
        content_root=content_root,
    )
    return confined


def approve(
    target: Path | str,
    *,
    approved_by: str,
    plan_sha256: str,
    profile: str,
    content_root: Path | None = None,
) -> dict[str, Any]:
    """Approve a requested style override by a human principal."""
    p = Path(target)
    if not p.is_file():
        p = override_path(str(target), profile=profile, content_root=content_root)
    if not p.is_file():
        raise OverrideError(f"style override file not found: {p}")

    root = (content_root or resolve_content_root()).resolve()
    expected_profile_root = (root / _safe_segment(profile, "profile")).resolve()
    p_resolved = p.resolve()
    if not p_resolved.is_relative_to(expected_profile_root):
        raise OverrideError(
            f"cross-tenant style override access rejected: {p} is outside profile {profile!r}"
        )

    confined = confined_output_path(p, content_root=(content_root or resolve_content_root()))
    doc = json.loads(confined.read_text(encoding="utf-8"))

    if doc.get("profile") and doc["profile"] != profile:
        raise OverrideError(
            f"style override profile mismatch: record belongs to {doc['profile']!r}, not {profile!r}"
        )
    if not approved_by or not approved_by.strip():
        raise OverrideError("approved_by is required and cannot be empty or whitespace")
    if doc.get("plan_sha256") != plan_sha256:
        raise OverrideError(
            f"plan_sha256 mismatch: override has {doc.get('plan_sha256')}, approval requested for {plan_sha256}"
        )
    if doc.get("status") not in CLOSED_STATUSES:
        raise OverrideError(f"cannot approve override with unknown status {doc.get('status')!r}")

    doc["status"] = "approved"
    doc["approved_by"] = approved_by.strip()
    doc["approved_at"] = _utc_now_iso()
    doc["profile"] = profile
    doc["approval_seal"] = _compute_seal(doc)

    errs = minischema.validate(doc, STYLE_OVERRIDE_SCHEMA)
    if errs:
        raise OverrideError(f"invalid style-override record on approve: {errs}")

    tmp_p = confined.with_suffix(".tmp")
    tmp_p.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    tmp_p.replace(confined)

    _record_history(
        profile,
        {
            "event": "style_override_approved",
            "run_id": doc.get("run_id"),
            "slug": doc.get("slug"),
            "approved_by": approved_by.strip(),
            "plan_sha256": plan_sha256,
            "ts": _utc_now_iso(),
        },
        content_root=content_root,
    )
    return doc


def approve_for_run(
    run_id: str | None,
    *,
    profile: str,
    approved_by: str,
    plan_sha256: str,
    content_root: Path | None = None,
) -> Path | None:
    """Find and approve any pending requested style-override.json for this run/profile."""
    if not run_id or not run_id.strip():
        raise OverrideError("run_id is required to approve a style override")
    if not plan_sha256 or not plan_sha256.strip():
        raise OverrideError("plan_sha256 is required to approve a style override")

    root = content_root or resolve_content_root()
    remix_dir = root / _safe_segment(profile, "profile") / "video" / "remix"
    if not remix_dir.is_dir():
        return None

    candidates: list[Path] = []
    for p in sorted(remix_dir.glob(f"*/{FILENAME}")):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            if doc.get("status") == "requested" and doc.get("run_id") == run_id:
                candidates.append(p)
        except Exception:  # nosec B112
            continue

    if not candidates:
        return None

    target = candidates[-1]
    approve(
        target,
        approved_by=approved_by,
        plan_sha256=plan_sha256,
        profile=profile,
        content_root=content_root,
    )
    return target


def admit(  # noqa: C901
    target: Path | str,
    *,
    run_id: str,
    current_plan_sha256: str,
    reference_path: Path | str | None = None,
    profile: str,
    content_root: Path | None = None,
) -> dict[str, Any]:
    """Verify and admit style departures for an approved run. Refuses on any mismatch."""
    if not is_enabled():
        raise OverrideError(f"{ENV_ENABLED} is off: style overrides are disabled by policy")

    p = Path(target)
    if not p.is_file():
        p = override_path(str(target), profile=profile, content_root=content_root)
    if not p.is_file():
        raise OverrideError(f"style override record not found: {p}")

    root = (content_root or resolve_content_root()).resolve()
    expected_profile_root = (root / _safe_segment(profile, "profile")).resolve()
    p_resolved = p.resolve()
    if not p_resolved.is_relative_to(expected_profile_root):
        raise OverrideError(
            f"cross-tenant style override access rejected: {p} is outside profile {profile!r}"
        )

    confined = confined_output_path(p, content_root=(content_root or resolve_content_root()))
    try:
        doc = json.loads(confined.read_text(encoding="utf-8"))
    except Exception as exc:
        raise OverrideError(f"malformed style override record: {exc}") from exc

    errs = minischema.validate(doc, STYLE_OVERRIDE_SCHEMA)
    if errs:
        raise OverrideError(f"style override failed schema validation: {errs}")

    if doc.get("profile") and doc["profile"] != profile:
        raise OverrideError(
            f"style override profile mismatch: record belongs to {doc['profile']!r}, not {profile!r}"
        )

    if doc.get("status") != "approved":
        raise OverrideError(f"status must be 'approved', got {doc.get('status')!r}")
    if not doc.get("approved_by") or not str(doc.get("approved_by")).strip():
        raise OverrideError("missing or empty approved_by")
    if doc.get("run_id") != run_id:
        raise OverrideError(
            f"run_id mismatch: record has {doc.get('run_id')!r}, current run is {run_id!r}"
        )
    if doc.get("plan_sha256") != current_plan_sha256:
        raise OverrideError("plan_sha256 mismatch: plan was edited after approval")

    ref_to_check = reference_path or doc.get("reference", {}).get("path")
    if not ref_to_check:
        raise OverrideError("missing reference file path in style override record")
    ref_p = Path(ref_to_check)
    if not ref_p.is_file():
        raise OverrideError(f"reference video file not found or inaccessible: {ref_to_check}")
    live_ref_sha = compute_sha256(ref_p)
    if live_ref_sha != doc.get("reference", {}).get("sha256"):
        raise OverrideError("reference file hash mismatch: source video modified or replaced")

    expected_seal = _compute_seal(doc)
    if not doc.get("approval_seal") or not hmac.compare_digest(doc["approval_seal"], expected_seal):
        raise OverrideError(
            "approval_seal verification failed: record has been tampered with or unauthenticated"
        )

    illegal = set(doc.get("departures", {}).keys()) - CLOSED_DEPARTURES
    if illegal:
        raise OverrideError(f"departure keys outside closed allowlist: {sorted(illegal)}")

    _record_history(
        profile,
        {
            "event": "style_override_used",
            "run_id": run_id,
            "slug": doc.get("slug"),
            "departures": list(doc.get("departures", {}).keys()),
            "ts": _utc_now_iso(),
        },
        content_root=content_root,
    )

    return {
        "departures": doc.get("departures", {}),
        "forbidden_names": doc.get("forbidden_names", []),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m gtm_core.style_override")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_req = sub.add_parser("request", help="Request a one-run style override")
    for a in ("--slug", "--run-id", "--plan-file", "--profile"):
        p_req.add_argument(a, required=True)
    p_req.add_argument("--reference", required=True, type=Path)
    p_req.add_argument("--rights", required=True, choices=sorted(CLOSED_RIGHTS))
    p_req.add_argument("--departures-json", required=True, help="JSON dict of departures")
    p_req.add_argument("--forbidden-names", nargs="*", default=[])

    p_app = sub.add_parser("approve", help="Approve a requested style override")
    p_app.add_argument("target", help="slug or path to style-override.json")
    for a in ("--approved-by", "--plan-sha256", "--profile"):
        p_app.add_argument(a, required=True)

    p_adm = sub.add_parser("admit", help="Verify and admit departures for an approved run")
    p_adm.add_argument("target", help="slug or path to style-override.json")
    for a in ("--run-id", "--plan-sha256", "--profile"):
        p_adm.add_argument(a, required=True)
    p_adm.add_argument("--reference", type=Path, default=None)

    args = parser.parse_args(argv)

    try:
        if args.cmd == "request":
            deps = json.loads(args.departures_json)
            out = request(
                slug=args.slug,
                run_id=args.run_id,
                reference_path=args.reference,
                rights=args.rights,
                departures=deps,
                plan_path=args.plan_file,
                forbidden_names=args.forbidden_names,
                profile=args.profile,
            )
            print(json.dumps({"path": str(out), "status": "requested"}, indent=2))
        elif args.cmd == "approve":
            res = approve(
                args.target,
                approved_by=args.approved_by,
                plan_sha256=args.plan_sha256,
                profile=args.profile,
            )
            print(json.dumps(res, indent=2))
        elif args.cmd == "admit":
            res = admit(
                args.target,
                run_id=args.run_id,
                current_plan_sha256=args.plan_sha256,
                reference_path=args.reference,
                profile=args.profile,
            )
            print(json.dumps(res, indent=2))
    except (OverrideError, ConfinementError, json.JSONDecodeError, ValueError) as exc:
        print(f"[style_override] {exc}", file=sys.stderr)
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
