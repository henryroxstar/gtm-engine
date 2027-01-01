"""Key-scoped edits to ``PROFILE.md`` and ``knowledge/BRAND.toml`` (PRD-075 A1-R3).

Both files have several owners: the card editor owns the identity, market, palette and pillar
keys; the products API owns ``products:`` and ``default_product``; ``email_tool_set`` owns
``email_tool:``; ``brandkit.set_identity_value`` owns the ``[identity]`` handles; a tenant owns
``[disclosure]``. Re-rendering either whole file from the draft (what the card save did) destroys
every other owner's work, so a card save changes only the keys the cards own.

This module is pure: it takes the live text plus the rendered text of the draft before and after
the edit, and returns the new live text, or raises :class:`KeyEditUnverified`. The caller writes.
The method is ``product_declare``'s: locate each key, replace its value, re-parse with the reader a
run uses, and require "only these keys changed". Anything else writes nothing.

The pure edits above are the one writer. ``python -m gtm_core.profile_keys set`` is the operator's
second adapter over them (PRD-075 A1-R21): one owned key, under the company lock, denied to the brain
(``agent.permissions.DESTRUCTIVE_COMMANDS``). Standard library plus ``gtm_core.run_scope`` (the strict
``products:`` reader) and the lock and atomic-write helpers.
"""

from __future__ import annotations

import argparse
import json
import re
import stat
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path

from . import fsio, run_scope
from .email_tool_set import _read_back as _email_tool_of
from .locks import LockBusy, profile_lock
from .paths import _safe_segment, resolve_content_root, resolve_profiles_root

#: ``PROFILE.md`` keys the card editor owns (A1-R3). Not here: ``products``/``default_product`` (the
#: products API), ``email_tool`` (``email_tool_set``), the budget keys (PRD-075 R5), ``voice_style``
#: (a per-person override; new profiles leave it empty, A1-R4) and the connector plans.
PROFILE_OWNED_KEYS: tuple[str, ...] = (
    "name",
    "title",
    "email_signature",
    "company",
    "brand_name",
    "target_markets",
    "language",
    "segment_mix",
    "brand_palette",
    "content_pillars",
    "social_handle",
)

#: ``BRAND.toml`` leaf paths the cards own. Not here: ``[identity]`` (``brandkit``), ``[cta].url``
#: (derived from product references), typography and the rest. ``disclosure.line`` IS here
#: (PRD-106 ``PC-R7``): it is the tenant's own compliance line, and a hosted customer has no CLI, so
#: ``PATCH /v1/profiles/{p}/structured`` — a person-only route — is how they set it. Both adapters
#: over these paths stay person-only; the brain holds neither.
BRAND_OWNED_PATHS: frozenset[str] = frozenset(
    {
        "meta.brand_name",
        "palette.canvas",
        "palette.primary",
        "palette.accent",
        "palette.secondary",
        "palette.status.live_ok",
        "palette.status.success",
        "palette.status.warning",
        "captions.highlight_colour",
        "disclosure.line",
    }
)

_TABLE_RE = re.compile(r"^\s*\[([^\[\]]+)\]\s*(?:#.*)?$")


class KeyEditUnverified(ValueError):
    """The edit could not be proven to change only the owned keys; nothing should be written."""


# ── PROFILE.md ────────────────────────────────────────────────────────────────


def _profile_key_lines(lines: list[str], key: str) -> list[int]:
    prefix = f"{key}:"
    return [i for i, line in enumerate(lines) if line.startswith(prefix)]


def edit_profile_md(live: str, old_render: str, new_render: str) -> str:
    """``live`` with every owned key whose rendered value moved from ``old_render`` to ``new_render``.

    Line endings are preserved: the analysis is on the LF view and a CRLF file is put back as CRLF.
    """
    crlf = "\r\n" in live
    live_lines = live.replace("\r\n", "\n").split("\n")
    old_lines = old_render.split("\n")
    new_lines = new_render.split("\n")
    targets: dict[int, str] = {}
    for key in PROFILE_OWNED_KEYS:
        old_at, new_at = _profile_key_lines(old_lines, key), _profile_key_lines(new_lines, key)
        if len(old_at) != 1 or len(new_at) != 1:
            continue  # the renderer does not emit this key
        if old_lines[old_at[0]] == new_lines[new_at[0]]:
            continue
        live_at = _profile_key_lines(live_lines, key)
        if len(live_at) != 1:
            raise KeyEditUnverified(f"PROFILE.md has no single `{key}:` line to change")
        targets[live_at[0]] = new_lines[new_at[0]]

    edited = list(live_lines)
    for index, line in targets.items():
        edited[index] = line
    new_live = "\n".join(edited)

    if len(edited) != len(live_lines) or {
        i for i, (a, b) in enumerate(zip(live_lines, edited, strict=True)) if a != b
    } != {i for i in targets if live_lines[i] != targets[i]}:
        raise KeyEditUnverified("the edit changed lines other than the owned keys")
    try:
        before, after = run_scope._products_block(live), run_scope._products_block(new_live)
    except run_scope.ScopeError as exc:
        raise KeyEditUnverified("PROFILE.md's products block could not be read") from exc
    if before.get("products") != after.get("products") or before.get(
        "default_product"
    ) != after.get("default_product"):
        raise KeyEditUnverified("the edit would change the products")
    if _email_tool_of(live) != _email_tool_of(
        new_live
    ):  # which sequencer receives staged prospects
        raise KeyEditUnverified("the edit would change the email tool")
    return new_live.replace("\n", "\r\n") if crlf else new_live


# ── BRAND.toml ────────────────────────────────────────────────────────────────


def _leaves(table: dict, prefix: str = "") -> Iterator[tuple[str, object]]:
    for key, value in table.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict):
            yield from _leaves(value, path + ".")
        else:
            yield path, value


def _brand_key_line(lines: list[str], path: str) -> int | None:
    """The one line index holding ``path`` (``palette.status.live_ok``), or None."""
    table, _, key = path.rpartition(".")
    key_re = re.compile(rf"^\s*{re.escape(key)}\s*=")
    current = ""
    found: list[int] = []
    for i, line in enumerate(lines):
        header = _TABLE_RE.match(line)
        if header:
            current = header.group(1).strip()
        elif current == table and key_re.match(line):
            found.append(i)
    return found[0] if len(found) == 1 else None


def edit_brand_toml(live: str, old_render: str, new_render: str) -> str:
    """``live`` with every owned ``BRAND.toml`` leaf that moved between the two renders."""
    try:
        old_leaves = dict(_leaves(tomllib.loads(old_render)))
        new_leaves = dict(_leaves(tomllib.loads(new_render)))
        live_parsed = tomllib.loads(live)
    except tomllib.TOMLDecodeError as exc:
        raise KeyEditUnverified("BRAND.toml could not be read") from exc
    moved = sorted(
        p for p in BRAND_OWNED_PATHS if p in new_leaves and old_leaves.get(p) != new_leaves[p]
    )
    live_lines = live.replace("\r\n", "\n").split("\n")
    new_lines = new_render.split("\n")
    crlf = "\r\n" in live
    edited = list(live_lines)
    for path in moved:
        at_live, at_new = _brand_key_line(live_lines, path), _brand_key_line(new_lines, path)
        if at_live is None or at_new is None:
            raise KeyEditUnverified(f"BRAND.toml has no single `{path}` line to change")
        edited[at_live] = new_lines[at_new]
    new_live = "\n".join(edited)

    expected = dict(_leaves(live_parsed))
    for path in moved:
        expected[path] = new_leaves[path]
    try:
        actual = dict(_leaves(tomllib.loads(new_live)))
    except tomllib.TOMLDecodeError as exc:
        raise KeyEditUnverified("the edit left BRAND.toml unreadable") from exc
    if actual != expected or len(edited) != len(live_lines):
        raise KeyEditUnverified("the edit changed keys other than the owned ones")
    return new_live.replace("\n", "\r\n") if crlf else new_live


# ── operator CLI ──────────────────────────────────────────────────────────────

#: Every character a line reader may split on; a value holding one could add a key to the file.
_LINE_BREAK = re.compile("[\x00-\x1f\x7f-\x9f  ]")
_PROFILE_LINE_PREFIX = re.compile(r"^[a-z_]+:\s*")


def _atomic_write(path: Path, text: str) -> None:
    """Replace ``path`` keeping its permission bits (a reader may run as another user)."""
    fsio.atomic_write_text(path, text, mode=stat.S_IMODE(path.stat().st_mode))


def _read(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        raise run_scope.ScopeError("profile-file-missing", f"{path.name} does not exist.") from None
    except UnicodeDecodeError:
        raise run_scope.ScopeError(
            "profile-update-unverified", f"{path.name} is not UTF-8."
        ) from None


def _edit_profile_key(live: str, key: str, value: str) -> str:
    lf = live.replace("\r\n", "\n").split("\n")
    at = _profile_key_lines(lf, key)
    prefix = _PROFILE_LINE_PREFIX.match(lf[at[0]]) if len(at) == 1 else None
    if prefix is None:
        raise KeyEditUnverified(f"PROFILE.md has no single `{key}:` line to change")
    return edit_profile_md(live, lf[at[0]], prefix.group(0) + value)


def _edit_brand_path(live: str, path: str, value: str) -> str:
    lf = live.replace("\r\n", "\n").split("\n")
    at = _brand_key_line(lf, path)
    if at is None:
        raise KeyEditUnverified(f"BRAND.toml has no single `{path}` line to change")
    new = list(lf)
    new[at] = f"{path.rpartition('.')[2]} = {json.dumps(value)}"
    return edit_brand_toml(live, live, "\n".join(new))


def set_key(
    profile: str,
    key: str,
    value: str,
    *,
    profiles_root: Path,
    content_root: Path,
    wait: bool = False,
) -> Path | None:
    """Set one card-owned key of ``profile``. Returns the file written, or None when nothing moved.

    ``key`` is a ``PROFILE.md`` key (``company``) or a ``BRAND.toml`` leaf path (``palette.primary``).
    ``wait=False`` raises :class:`~gtm_core.locks.LockBusy` when a run holds the company.

    Raises :class:`~gtm_core.run_scope.ScopeError` for every refusal; nothing is written then.
    """
    try:
        folder = profiles_root / _safe_segment(profile, "profile")
    except ValueError:
        raise run_scope.ScopeError(
            "profile-name-invalid", "That is not a valid company folder name."
        ) from None
    if key not in PROFILE_OWNED_KEYS and key not in BRAND_OWNED_PATHS:
        raise run_scope.ScopeError(
            "key-not-owned", f"The cards do not own `{run_scope._clean(key)}`."
        )
    if _LINE_BREAK.search(value) or not value.strip():
        raise run_scope.ScopeError("value-invalid", "The value must be one non-empty line.")
    path = folder / ("PROFILE.md" if key in PROFILE_OWNED_KEYS else "knowledge/BRAND.toml")
    with profile_lock(content_root, profile, blocking=wait):
        live = _read(path)
        try:
            edited = (
                _edit_profile_key(live, key, value)
                if key in PROFILE_OWNED_KEYS
                else _edit_brand_path(live, key, value)
            )
        except KeyEditUnverified as exc:
            raise run_scope.ScopeError("profile-update-unverified", str(exc)) from None
        if edited == live:
            return None
        _atomic_write(path, edited)
    return path


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # usage errors must not share exit 2 with a refusal
        self.print_usage(sys.stderr)
        self.exit(64, f"{self.prog}: error: {message}\n")


def _cli(argv: list[str] | None = None) -> int:
    parser = _Parser(prog="gtm_core.profile_keys", description=(__doc__ or "").split("\n")[0])
    sub = parser.add_subparsers(dest="verb", required=True)
    s = sub.add_parser("set", help="set one card-owned key of PROFILE.md or BRAND.toml")
    s.add_argument("--profile", required=True)
    s.add_argument("--key", required=True, metavar="KEY=VALUE")
    s.add_argument("--profiles-root", default=None, type=Path)
    s.add_argument("--content-root", default=None, type=Path)
    args = parser.parse_args(argv)
    key, sep, value = args.key.partition("=")
    if not sep:
        parser.error("--key must be KEY=VALUE")
    try:
        written = set_key(
            args.profile,
            key,
            value,
            profiles_root=args.profiles_root or resolve_profiles_root(),
            content_root=args.content_root or resolve_content_root(),
        )
    except run_scope.ScopeError as exc:
        print(f"[profile_keys] code: {exc.code}", file=sys.stderr)
        print(str(exc), file=sys.stderr)
        print("Next: Nothing was changed.", file=sys.stderr)
        return 2
    except LockBusy:
        print("[profile_keys] code: profile_busy", file=sys.stderr)
        print("A run is using this company right now. Nothing was changed.", file=sys.stderr)
        return 3
    except OSError as exc:
        print(f"[profile_keys] could not write ({type(exc).__name__}).", file=sys.stderr)
        return 1
    print(f"{key} set." if written else f"{key} already has that value.")
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
