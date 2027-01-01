"""Interactive blind labeling CLI and hash-pinned model graduation gate (PRD-102 ER-R3.3).

Imports strictly through post-PRD-101 barrel packages ``gtm_core.eval_calibration`` and
``gtm_core.build_eval_sheet``. Standalone <= 220 LOC, zero ``Any``, stdlib-only.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TypeGuard

from gtm_core import build_eval_sheet as _build_eval_sheet_pkg
from gtm_core.errors import ValidationError
from gtm_core.eval_calibration import Label, validate_label_dict
from gtm_core.models import resolve_model

__all__ = [
    "BUILD_EVAL_SHEET_BARREL",
    "InteractiveSessionSummary",
    "compute_body_template_sha256",
    "run_interactive_labeling",
    "validate_all_pack_downgrades",
    "validate_graduation_baseline",
    "validate_trigger_baseline",
]

BUILD_EVAL_SHEET_BARREL = _build_eval_sheet_pkg.__name__


class InteractiveSessionSummary(dict[str, object]):
    """Typed dictionary summary returned by :func:`run_interactive_labeling`."""


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_finite_num(value: object) -> TypeGuard[int | float]:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _load_existing_decisions(out_path: Path) -> list[dict[str, object]]:
    if not out_path.is_file():
        return []
    records: list[dict[str, object]] = []
    for lineno, line in enumerate(out_path.read_text(encoding="utf-8").splitlines(), start=1):
        text = line.strip()
        if not text:
            continue
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"{out_path}:{lineno}: malformed JSONL line: {exc}") from exc
        if not isinstance(obj, dict):
            raise ValidationError(f"{out_path}:{lineno}: expected JSON object")
        records.append(obj)
    return records


def _flush_decisions(out_path: Path, records: Sequence[Mapping[str, object]]) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(json.dumps(dict(r), ensure_ascii=False) + "\n" for r in records)
    fd, tmp_name = tempfile.mkstemp(dir=out_path.parent, prefix=f".{out_path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    replaced = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, out_path)
        replaced = True
    finally:
        if not replaced:
            tmp_path.unlink(missing_ok=True)


def _minority_pct(records: Sequence[Mapping[str, object]], mode: str) -> float:
    if not records:
        return 0.0
    if mode == "binary":
        pos = sum(1 for r in records if r.get("send_it") is True)
        neg = len(records) - pos
        return round(min(pos, neg) / len(records) * 100.0, 1)
    wins_a = sum(1 for r in records if r.get("winner") == "1")
    wins_b = sum(1 for r in records if r.get("winner") == "2")
    denom = wins_a + wins_b
    return round(min(wins_a, wins_b) / denom * 100.0, 1) if denom else 0.0


def run_interactive_labeling(
    items: Sequence[Mapping[str, object]],
    *,
    out_path: Path,
    mode: str = "binary",
    spec_path: Path | None = None,
    csv_path: Path | None = None,
    read_key: Callable[[str], str] = input,
    emit: Callable[[str], None] = print,
) -> dict[str, object]:
    """Run blind keystroke labeling with resume and ``[b]`` undo.

    ``mode="binary"`` accepts ``[y/n/s/b/q]`` and writes ``Label.to_dict()`` rows validated
    against ``gtm_core.eval_calibration.validate_label_dict``. ``mode="pairwise"`` accepts
    ``[1/2/t/s/b/q]`` for ``gtm_core.rubric_compile`` pairwise comparisons.
    """
    if mode not in ("binary", "pairwise"):
        raise ValidationError(f"unsupported mode {mode!r}; expected 'binary' or 'pairwise'")

    default_spec_sha = (
        _sha256_bytes(spec_path.read_bytes()) if spec_path and spec_path.is_file() else None
    )
    default_csv_sha = (
        _sha256_bytes(csv_path.read_bytes()) if csv_path and csv_path.is_file() else None
    )
    existing = _load_existing_decisions(out_path)
    done_ids = {str(r.get("row_id") or r.get("pair_id") or "") for r in existing}
    decisions: list[dict[str, object]] = list(existing)
    history: list[tuple[int, dict[str, object] | None]] = []

    idx = 0
    total = len(items)
    while idx < total:
        item = items[idx]
        item_id = str(item.get("row_id") or item.get("pair_id") or f"row-{idx + 1}")
        if item_id in done_ids:
            idx += 1
            continue
        progress = (
            f"[{len(decisions) + 1}/{total} · minority {_minority_pct(decisions, mode):.1f}%]"
        )
        prompt_keys = "[y/n/s/b/q]" if mode == "binary" else "[1/2/t/s/b/q]"
        emit(f"{progress} {item_id}: {str(item.get('preview') or item.get('subject') or '')[:120]}")
        key = read_key(f"{prompt_keys} > ").strip().lower()

        if key == "q":
            break
        if key == "b":
            if history:
                prev_idx, prev_rec = history.pop()
                if prev_rec is not None and decisions:
                    removed = decisions.pop()
                    done_ids.discard(str(removed.get("row_id") or removed.get("pair_id") or ""))
                    _flush_decisions(out_path, decisions)
                idx = prev_idx
            continue
        if key == "s":
            history.append((idx, None))
            idx += 1
            continue

        now_iso = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        if mode == "binary" and key in ("y", "n"):
            raw_touch = item.get("touch", 1)
            touch_val = raw_touch if _is_int(raw_touch) else 1
            item_digest = _sha256_bytes(
                json.dumps(dict(item), sort_keys=True, ensure_ascii=False).encode("utf-8")
            )
            label = Label(
                row_id=item_id,
                spec_sha256=str(item.get("spec_sha256") or default_spec_sha or item_digest),
                csv_sha256=str(item.get("csv_sha256") or default_csv_sha or item_digest),
                send_it=(key == "y"),
                touch=touch_val,
                note="",
                injected=False,
                injected_rule=None,
                labeled_at=now_iso,
            )
            row_dict = label.to_dict()
            errors = validate_label_dict(row_dict)
            if errors:
                raise ValidationError(f"invalid generated label for {item_id!r}: {errors}")
            decisions.append(row_dict)
            done_ids.add(item_id)
            history.append((idx, row_dict))
            _flush_decisions(out_path, decisions)
            idx += 1
        elif mode == "pairwise" and key in ("1", "2", "t"):
            pair_rec: dict[str, object] = {
                "pair_id": item_id,
                "winner": "tie" if key == "t" else key,
                "labeled_at": now_iso,
            }
            decisions.append(pair_rec)
            done_ids.add(item_id)
            history.append((idx, pair_rec))
            _flush_decisions(out_path, decisions)
            idx += 1
        else:
            emit(f"Invalid key {key!r}; expected {prompt_keys}")

    return {
        "mode": mode,
        "total_items": total,
        "labeled_count": len(decisions),
        "minority_pct": _minority_pct(decisions, mode),
        "out_path": str(out_path),
    }


def compute_body_template_sha256(skill_name: str, *, repo_root: Path) -> str:
    """Return SHA-256 hex digest of ``plugin/skills/<skill_name>/body_template.md``."""
    body_file = repo_root / "plugin" / "skills" / skill_name / "body_template.md"
    if not body_file.is_file():
        raise FileNotFoundError(f"missing skill body template: {body_file}")
    return hashlib.sha256(body_file.read_bytes()).hexdigest()


def validate_graduation_baseline(
    baseline_path: Path,
    *,
    skill_name: str,
    candidate_role: str,
    repo_root: Path,
    registry_path: Path | None = None,
) -> dict[str, object]:
    """Fail-closed anti-Goodhart baseline verification for downgraded pack nodes (ER-R3.3)."""
    data = json.loads(baseline_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValidationError(f"{baseline_path}: baseline must be a JSON object")

    required_keys = (
        "skill_version",
        "body_template_sha256",
        "candidate_model",
        "baseline_model",
        "n_tasks",
        "pass_hat_3_delta",
        "recorded_at",
    )
    missing = [k for k in required_keys if k not in data]
    if missing:
        raise ValidationError(f"{baseline_path}: missing required baseline keys: {missing}")

    live_sha = compute_body_template_sha256(skill_name, repo_root=repo_root)
    if data["body_template_sha256"] != live_sha:
        raise ValidationError(
            f"{baseline_path}: body_template_sha256 drift for {skill_name!r} "
            f"(baseline={str(data['body_template_sha256'])[:12]} != live={live_sha[:12]})"
        )

    live_model = resolve_model(candidate_role, registry_path=registry_path).model
    if data["candidate_model"] != live_model:
        raise ValidationError(
            f"{baseline_path}: candidate_model drift ({data['candidate_model']!r} != {live_model!r})"
        )

    n_tasks = data["n_tasks"]
    delta = data["pass_hat_3_delta"]
    if not _is_int(n_tasks) or int(n_tasks) < 20:
        raise ValidationError(f"{baseline_path}: n_tasks must be an int >= 20 (got {n_tasks!r})")
    if not _is_finite_num(delta) or float(delta) < 0.0:
        raise ValidationError(
            f"{baseline_path}: pass_hat_3_delta must be finite >= 0.0 (got {delta!r})"
        )

    kappa = data.get("judge_kappa")
    ci_lo = data.get("judge_ci95_lower")
    judge_ok = (
        _is_finite_num(kappa)
        and _is_finite_num(ci_lo)
        and float(kappa) >= 0.65
        and float(ci_lo) > 0.55
    )
    pair_n = data.get("human_pairwise_n")
    win_tie = data.get("human_win_tie_rate")
    human_ok = (
        _is_int(pair_n) and _is_finite_num(win_tie) and int(pair_n) >= 20 and float(win_tie) >= 0.50
    )
    if not (judge_ok or human_ok):
        raise ValidationError(
            f"{baseline_path}: requires calibrated judge (kappa >= 0.65, ci95_lower > 0.55) "
            "or blind human pairwise validation (N >= 20, win_tie_rate >= 0.50)"
        )
    return data


def validate_all_pack_downgrades(
    repo_root: Path,
    *,
    baselines_dir: Path,
    registry_path: Path | None = None,
) -> list[str]:
    """Verify every downgraded pack node across ``packs/*/graphs/*.toml`` has a valid baseline."""
    from gtm_core.packs.loader import load_pack_graph

    verified: list[str] = []
    packs_dir = repo_root / "packs"
    if not packs_dir.is_dir():
        return verified
    for graph_path in sorted(packs_dir.glob("*/graphs/*.toml")):
        graph = load_pack_graph(graph_path)
        for node in graph.nodes:
            if not node.model_role or node.external_effect:
                continue
            spec = resolve_model(node.model_role, registry_path=registry_path)
            if spec.tier_rank >= 2 or node.model_role == "brain_radar":
                continue
            skill_name = node.skill or node.id
            baseline = baselines_dir / f"{skill_name}.json"
            if not baseline.is_file():
                raise ValidationError(
                    f"{graph_path}:{node.id}: downgraded role {node.model_role!r} "
                    f"missing required graduation baseline {baseline}"
                )
            validate_graduation_baseline(
                baseline,
                skill_name=skill_name,
                candidate_role=node.model_role,
                repo_root=repo_root,
                registry_path=registry_path,
            )
            verified.append(f"{graph.pack}/{graph.variant}:{node.id}")
    return verified


def validate_trigger_baseline(
    baseline_path: Path,
    *,
    heldout_path: Path | None = None,
) -> dict[str, object]:
    """Validate ``evals/baselines/trigger_eval_baseline.json`` (GM-T20 contract)."""
    data = json.loads(baseline_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValidationError(f"{baseline_path}: trigger baseline must be a JSON object")
    rate = data.get("heldout_pass_rate")
    false_triggers = data.get("false_triggers")
    if not _is_finite_num(rate) or float(rate) < 0.90 or float(rate) > 1.0:
        raise ValidationError(
            f"{baseline_path}: heldout_pass_rate must be finite in [0.90, 1.0] (got {rate!r})"
        )
    if not _is_int(false_triggers) or int(false_triggers) != 0:
        raise ValidationError(f"{baseline_path}: false_triggers must be 0 (got {false_triggers!r})")
    if heldout_path is not None and heldout_path.is_file():
        heldout_obj = json.loads(heldout_path.read_text(encoding="utf-8"))
        cases = heldout_obj.get("cases") if isinstance(heldout_obj, dict) else []
        if isinstance(cases, list) and data.get("n_heldout") != len(cases):
            raise ValidationError(
                f"{baseline_path}: n_heldout={data.get('n_heldout')!r} != {len(cases)} in {heldout_path}"
            )
        live_sha = _sha256_bytes(heldout_path.read_bytes())
        if data.get("heldout_sha256") != live_sha:
            raise ValidationError(
                f"{baseline_path}: heldout_sha256 drift ({data.get('heldout_sha256')!r} != {live_sha!r})"
            )
    return data
