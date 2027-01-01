"""Runtime loader for compiled declarative role rubrics (PRD-074).

Loads compiled criteria and exemplars from `rubric_<role>.toml` via
`resolve_knowledge_file` when present, falling back cleanly to None (built-in
code defaults) when absent.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from gtm_core.paths import resolve_knowledge_file, resolve_profiles_root


def load_compiled_rubric(
    profile: str,
    role: str = "judge",
    product: str | None = None,
    overlay: str | None = None,
    profiles_root: Path | None = None,
) -> dict[str, Any] | None:
    """Load compiled declarative rubric for a role if present, else return None.

    Follows standard overlay -> product -> profile knowledge resolution.
    """
    root = profiles_root if profiles_root is not None else resolve_profiles_root()
    filename = f"rubric_{role}.toml"
    path = resolve_knowledge_file(root, profile, filename, product=product, overlay=overlay)
    if not path.is_file():
        return None

    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
