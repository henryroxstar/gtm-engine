"""Where one erasure's receipt is kept (PRD-081 GE-R16). Split out of :mod:`gtm_core.erasure`,
which re-exports these names, under the §R10 file-length rule.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from gtm_core import suppression
from gtm_core.erasure_subject import ErasureRefused, Receipt
from gtm_core.fsio import atomic_write_text
from gtm_core.prospect_paths import WORKSPACE_DIRNAME

#: The shape ``new_erasure_id`` makes, the only erasure id accepted: a caller-chosen one becomes a
#: file name and a log key, and could name the person (D13 review, 2026-11-16).
GENERATED_ID = re.compile(r"er-[0-9a-f]{16}")

#: Where a run's receipt is kept (GE-R16), under the content root it describes. A hosted workspace's
#: sits in ``_workspace/erasures/``: the folder the tenant's account export lists, and one no tenant
#: run may write (``agent.ledger_guard.RESERVED_DIRS``). Any other tree's sits in ``_system/erasures/``,
#: equally reserved, because creating ``_workspace`` would make a single-tenant tree read as hosted
#: (``gtm_core.suppression._is_hosted_root``).
RECEIPTS_DIRNAME = "erasures"
_RECEIPT_VERSIONS = 100


def receipt_path(content_root: Path, erasure_id: str) -> Path:
    """The first run's receipt for ``erasure_id`` (:func:`write_receipt` numbers a resumed run's)."""
    root = Path(content_root)
    home = WORKSPACE_DIRNAME if suppression.workspace_ledger_of(root) is not None else "_system"
    return root / home / RECEIPTS_DIRNAME / f"{erasure_id}.json"


def write_receipt(content_root: Path, receipt: Receipt) -> Path:
    """Keep ``receipt`` inside the tree it describes and return where. A real run's job calls it; a
    preview changes nothing, so it keeps none.

    Never overwrites: a resumed run (the same erasure id) is kept as ``<id>.2.json`` and on, so the
    first run's list of deleted files survives. The name is claimed with an exclusive create, then the
    content replaces the empty claim atomically; ``receipt.saved_as`` names it, in the kept copy too.
    Refuses (:class:`ErasureRefused`) an id the job did not make, and a folder that is a link or
    resolves outside the content root.
    """
    if not GENERATED_ID.fullmatch(receipt.erasure_id):
        raise ErasureRefused("the erasure id is not one the erasure job makes")
    root = Path(content_root)
    first = receipt_path(root, receipt.erasure_id)
    folder, base = first.parent, root.resolve()

    def _unsafe(p: Path) -> bool:
        return p.is_symlink() or (p.exists() and not p.resolve().is_relative_to(base))

    if _unsafe(folder.parent) or _unsafe(folder):
        raise ErasureRefused(f"{folder} is a link or leaves the content root: no receipt was kept")
    folder.mkdir(parents=True, exist_ok=True)
    for n in range(1, _RECEIPT_VERSIONS + 1):
        path = first if n == 1 else folder / f"{receipt.erasure_id}.{n}.json"
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o644))
        except FileExistsError:
            continue
        receipt.saved_as = path.relative_to(root).as_posix()
        try:
            text = json.dumps(receipt.to_dict(), indent=2, ensure_ascii=False) + "\n"
            atomic_write_text(path, text, mode=0o644)
        except OSError:
            receipt.saved_as = None
            path.unlink(missing_ok=True)
            raise
        return path
    raise ErasureRefused(f"{_RECEIPT_VERSIONS} receipts already kept for {receipt.erasure_id}")


def keep_receipt(content_root: Path, receipt: Receipt) -> bool:
    """:func:`write_receipt` for a finished erasure, never raising: the erasure is done whatever
    happens here, so its receipt is returned either way, and one that could not be kept says why
    (``save_error``). Both the hosted job and the operator command call this."""
    try:
        write_receipt(content_root, receipt)
    except (ErasureRefused, OSError) as exc:
        receipt.saved_as = None
        receipt.save_error = f"the receipt was not kept: {exc}"
        return False
    return True
