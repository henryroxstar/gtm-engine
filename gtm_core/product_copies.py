"""Find (and, on request, remove) per-product copies of a company file that say nothing new
(PRD-075 A1-R4, audit F1; test plan T33, T42(d)).

Before A1, onboarding gave every product folder its own copy of the company's ICP, market-scan
configuration and gift-artifact bank, even when the body was identical. The resolver prefers a product
copy over the company file, so such a copy silently shadows every later edit of the company file: a
founder's ICP change never reached a product run. Onboarding no longer writes them
(``agent/onboard/render.py`` writes one only when its body differs). This is the one-time clean-up of
the ones already on disk.

* **Report by default.** ``--apply`` is the only thing that removes anything.
* **Body, not bytes.** A copy counts as identical when its body (the lifecycle frontmatter ignored, line
  endings normalised) equals the company file's, so a different ``refreshed:`` stamp does not save it.
  A copy with its own body is never touched.
* **Only what onboarding wrote:** ``icp-personas.md``, ``market-scan-config.md`` and
  ``gift-artifacts.txt`` under ``products/<slug>/``. A product's own files (``PRODUCT.md``, hooks, angles)
  are not candidates; a product folder or file that is a link is skipped.
* **Appends before it removes, and is safe to re-run.** Each removed file is saved under
  ``content/<profile>/product-copies-removed/`` first; a marker (``.product-copies-cleaned``) records what
  went. The marker only records: every run looks at the disk, so a copy that appears later is found.
* **Names its target.** ``--profiles-root`` and ``--content-root`` are required (no default root is
  guessed), and the run takes the company lock without waiting.

``python -m gtm_core.product_copies --profile P --profiles-root R --content-root R [--apply]``.
Destructive when applied: operator-typed, never a skill (``tests/lint/destructive_reachability.py``).
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .fsio import atomic_write_text
from .knowledge_meta import parse_frontmatter
from .locks import LockBusy, profile_lock
from .paths import _safe_segment

#: The company files onboarding used to copy into a product folder, each beside its company original.
CANDIDATES: dict[str, str] = {
    "icp-personas.md": "knowledge/icp-personas.md",
    "market-scan-config.md": "knowledge/market-scan-config.md",
    "gift-artifacts.txt": "knowledge/gift-artifacts.txt",
}
MARKER = ".product-copies-cleaned"
SAVED_DIR = "product-copies-removed"


@dataclass(frozen=True)
class Copy:
    slug: str
    name: str
    identical: bool

    @property
    def path(self) -> str:
        return f"products/{self.slug}/{self.name}"


def _body(path: Path) -> str | None:
    if path.is_symlink() or not path.is_file():
        return None
    try:
        text = path.read_bytes().decode("utf-8").replace("\r\n", "\n")
    except (OSError, UnicodeDecodeError):
        return None
    return parse_frontmatter(text)[1].strip()


def scan(profile: str, *, profiles_root: Path) -> list[Copy]:
    """Every product-folder copy of a company file, and whether its body equals the company's."""
    company = Path(profiles_root) / _safe_segment(profile, "profile")
    products = company / "products"
    if products.is_symlink() or not products.is_dir():
        return []
    found: list[Copy] = []
    for folder in sorted(p for p in products.iterdir() if p.is_dir() and not p.is_symlink()):
        for name, original in CANDIDATES.items():
            mine, theirs = _body(folder / name), _body(company / original)
            if mine is not None and theirs is not None:
                found.append(Copy(folder.name, name, mine == theirs))
    return found


def _remove(copy: Copy, company: Path, saved_root: Path) -> dict | None:
    source = company / copy.path
    saved_as = f"{copy.slug}__{copy.name}"
    try:
        data = source.read_bytes()
        saved_root.mkdir(parents=True, exist_ok=True)
        (saved_root / saved_as).write_bytes(data)  # appended before anything is removed
        source.unlink()
    except OSError as exc:
        print(f"could not remove {copy.path}: {exc}", file=sys.stderr)
        return None
    return {"path": copy.path, "saved_as": saved_as}


def apply(profile: str, *, profiles_root: Path, content_root: Path) -> list[dict]:
    """Remove every identical copy (saving each first) and record the marker. Returns what was removed.
    Raises :class:`~gtm_core.locks.LockBusy` when a run holds the company."""
    company = Path(profiles_root) / _safe_segment(profile, "profile")
    root = Path(content_root) / profile
    with profile_lock(content_root, profile, blocking=False):
        removed = [
            entry
            for copy in scan(profile, profiles_root=profiles_root)
            if copy.identical and (entry := _remove(copy, company, root / SAVED_DIR))
        ]
        if removed:
            marker = root / MARKER
            try:
                earlier = json.loads(marker.read_text(encoding="utf-8")).get("removed", [])
            except (OSError, ValueError):
                earlier = []
            stamp = datetime.now(UTC).isoformat(timespec="seconds")
            atomic_write_text(
                marker, json.dumps({"at": stamp, "removed": [*earlier, *removed]}, indent=2) + "\n"
            )
    return removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m gtm_core.product_copies",
        description="Report (default) or remove per-product copies identical to the company file.",
    )
    parser.add_argument("--profile", required=True)
    parser.add_argument("--profiles-root", required=True)
    parser.add_argument("--content-root", required=True)
    parser.add_argument("--apply", action="store_true", help="remove the identical copies")
    args = parser.parse_args(argv)
    profiles_root, content_root = Path(args.profiles_root), Path(args.content_root)
    try:
        found = scan(args.profile, profiles_root=profiles_root)
        identical = [c for c in found if c.identical]
        own = [c for c in found if not c.identical]
        print("identical to the company file (removable with --apply):")
        print("".join(f"  {c.path}\n" for c in identical) or "  (none)\n", end="")
        print("own body (kept):")
        print("".join(f"  {c.path}\n" for c in own) or "  (none)\n", end="")
        if args.apply:
            removed = apply(args.profile, profiles_root=profiles_root, content_root=content_root)
            print(
                f"removed {len(removed)} (saved under {SAVED_DIR}/ in the company's content folder)"
            )
    except LockBusy:
        print("a run is using this company; try again when it finishes", file=sys.stderr)
        return 3
    except ValueError as exc:
        print(f"nothing changed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
