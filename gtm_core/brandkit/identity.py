"""Identity-handle writes — the closed writable-key set and the targeted, verified TOML edit.

Split from brandkit.py (PRD-101 PI-R4.1 Batch 6.9); code moved verbatim.
"""

from __future__ import annotations

import os
import re
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..paths import _safe_segment
from .kit import BRAND_FILENAME, lookup

__all__ = [
    "_WRITABLE_IDENTITY_KEYS",
    "_LIST_VALUED_KEYS",
    "_VOICE_ENGINE_VALUES",
    "_VOICE_GRADE_VALUES",
    "_IDENTITY_HEADER_RE",
    "_SECTION_HEADER_RE",
    "_CONTROL_CHAR_RE",
    "_toml_scalar",
    "set_identity_value",
    "identity_write_target",
]


#: The ONLY ``[identity]`` subkeys this module will write. Bare names (no ``identity.``
#: prefix) — the CLI accepts the dotted form and strips it before checking membership.
_WRITABLE_IDENTITY_KEYS = frozenset(
    {
        "soul_id",
        "voice_id",
        "restyle_preset_id",
        "consent_note",
        "reference_element_ids",
        "voice_engine",
        "voice_grade",
        "heygen_avatar_id",
        # A SECOND voice handle, deliberately not folded into `voice_id`.
        #
        # `voice_id` names the Higgsfield voice element; this names the HeyGen clone. They are
        # different providers, different clone grades, and — the reason this is two keys rather
        # than one — `voice_grade` gates whether a voice may carry a shipped VO. With a single
        # slot, recording "professional" for the HeyGen clone would also mark the Higgsfield
        # instant clone as cleared to ship, which is the exact inversion of the truth the gate
        # exists to prevent. Added 2026-08-20 when a professional HeyGen clone made the
        # collision real.
        "heygen_voice_id",
        "heygen_voice_grade",
        # The operator-approved avatar LOOK, keyed by orientation. TWO keys, not one, and the
        # split is the point rather than an accident of naming.
        #
        # `heygen_avatar_id` says WHOSE face renders. Neither of these says that — they say which
        # of that avatar group's looks the operator actually approves of, which is a question
        # about wardrobe, framing and how they come across, and it had no home at all until
        # 2026-08-29. Without one, a look was picked by optimising orientation and resolution,
        # and a verification render shipped on the pinned digital twin while 40+ photo-avatar
        # looks sat unexamined in the same group at identical cost.
        #
        # WHY PER ORIENTATION: no single look serves both a 16:9 master and a 9:16 cut. A
        # 608x1080 portrait look rendered landscape fills 608 of 1920 columns and pads the rest;
        # that shipped on 2026-08-27. `video-avatar`'s own dual-ratio rule already says the two
        # are separate decisions, so the storage says it too — a single key would force exactly
        # the padding the rule forbids, and a cross-orientation fallback would reintroduce it
        # the moment only one orientation had been approved.
        #
        # WHAT THIS IS NOT: a default that applies itself. The value is a PROPOSAL the router
        # asks about at routing time, every run (`gtm_core.video_preflight.look_proposals`).
        # Storage exists to make the ask CHEAP — a one-line confirm naming the look — not to
        # skip it. The 2026-08-29 render was wrong because nobody was asked, so a stored look
        # that applied itself would reproduce that failure with a config file in front of it.
        # An empty value is therefore never a blocker; it changes the ask from a confirm to a
        # pick, and `LANE_REQUIREMENTS` deliberately lists neither key as a lane precondition.
        "heygen_look_landscape",
        "heygen_look_portrait",
    }
)

#: reference_element_ids is a list of strings; every other writable key is a plain string.
_LIST_VALUED_KEYS = frozenset({"reference_element_ids"})

#: Allowed values for identity.voice_engine — "" means "use the provider's default engine".
#: The first seven are Higgsfield's own engines: seed_audio (the default model) plus
#: text2speech_v2's five `variant` options. `qwen_audio` is a DIFFERENT model
#: (`qwen_audio_tts`, Alibaba) added 2026-08-19 because it is the only engine in this set that
#: exposes a real per-call `instruction` param for emotional/style direction — none of the other
#: six accept anything beyond voice_type + voice_id. Verified live: the same cloned voice
#: element (voice_type="element") that renders through text2speech_v2 also carries
#: `supported_models: [..., "qwen_audio"]` in its own metadata, so switching engines does not
#: require a second voice clone. A value outside this set is refused at write time rather than
#: surfacing as a provider error mid-render.
_VOICE_ENGINE_VALUES = frozenset(
    {
        "",
        "seed_audio",
        "elevenlabs",
        "minimax",
        "seed_speech",
        "vibe_voice",
        "cozy_voice",
        "qwen_audio",
    }
)

#: Allowed values for identity.voice_grade — how the cloned voice was produced, which is
#: ORTHOGONAL to ``voice_engine`` (which engine renders it). Do not conflate them: the same
#: voice_id can be instant-grade and render through ElevenLabs.
#:
#: "instant"      — cloned from a short sample (<2 min). The provider does NOT train a custom
#:                  model for this; it makes an educated guess from prior training data. Flat,
#:                  slightly-wrong output is the DOCUMENTED behaviour of this grade, not a
#:                  tuning failure — which is what the operator heard on 2026-08-19 ("voice
#:                  doesn't really sound like me").
#: "professional" — a dedicated model fine-tuned on 30 min–3 h of clean audio. This is the only
#:                  grade allowed to carry a shipped asset's VO (enforced by
#:                  gtm_core.shots_lint._lint_voice_grade).
#: ""             — unknown/unrecorded. Treated as NOT professional, fail-closed: a voice whose
#:                  provenance nobody wrote down is not evidence of a good one.
_VOICE_GRADE_VALUES = frozenset({"", "instant", "professional"})

_IDENTITY_HEADER_RE = re.compile(r"^\[identity\][ \t]*$", re.MULTILINE)

_SECTION_HEADER_RE = re.compile(r"^\[[^\]]+\][ \t]*$", re.MULTILINE)

#: Control characters (incl. newline) — an id/note is a single line by definition; rejecting
#: these keeps a value from smuggling a fake TOML key/section into the write.
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


def _toml_scalar(value: Any) -> str:
    """Render a Python value as a TOML literal for exactly the writable identity types
    (a string, or a list of strings). Anything else is a programming error, not user input —
    every caller of :func:`set_identity_value` already validated the shape before this runs."""
    if isinstance(value, list):
        return "[" + ", ".join(_toml_scalar(v) for v in value) + "]"
    if isinstance(value, str):
        # Basic-string escaping (backslash, double-quote); control chars are rejected by the
        # caller before this is ever reached, so no further escaping is needed for a single line.
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    raise TypeError(f"unsupported identity value type: {type(value)!r}")  # pragma: no cover


def _validate_identity_write(key: str, value: str | list[str], note: str | None) -> str:
    if not key.startswith("identity.") or key.count(".") != 1:
        raise ValueError(f"key must be 'identity.<subkey>', got {key!r}")
    subkey = key.removeprefix("identity.")
    if subkey not in _WRITABLE_IDENTITY_KEYS:
        raise ValueError(
            f"identity.{subkey} is not writable — allowed: "
            f"{sorted('identity.' + k for k in _WRITABLE_IDENTITY_KEYS)}"
        )
    is_list_key = subkey in _LIST_VALUED_KEYS
    if is_list_key:
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValueError(f"identity.{subkey} takes a list of strings")
        bad = [v for v in value if _CONTROL_CHAR_RE.search(v)]
    else:
        if not isinstance(value, str):
            raise ValueError(f"identity.{subkey} takes a string")
        bad = [value] if _CONTROL_CHAR_RE.search(value) else []
    if bad:
        raise ValueError(f"identity.{subkey} value contains control characters — refused")
    if subkey == "voice_engine" and value not in _VOICE_ENGINE_VALUES:
        raise ValueError(
            f"identity.voice_engine must be one of {sorted(_VOICE_ENGINE_VALUES)!r}, got {value!r}"
        )
    if subkey in ("voice_grade", "heygen_voice_grade") and value not in _VOICE_GRADE_VALUES:
        raise ValueError(
            f"identity.{subkey} must be one of {sorted(_VOICE_GRADE_VALUES)}, got {value!r}. "
            "This records HOW the voice was cloned, not which engine renders it — the two are "
            "orthogonal and must not be conflated."
        )
    if note is not None and _CONTROL_CHAR_RE.search(note):
        raise ValueError("--note contains control characters — refused")
    return subkey


def set_identity_value(
    path: Path,
    key: str,
    value: str | list[str],
    *,
    note: str | None = None,
    create: bool = False,
    now: str | None = None,
) -> None:
    """Write ``identity.<key>`` into the ``[identity]`` table of the kit at ``path``.

    A targeted TEXT edit, not a full TOML rewrite: locates (or creates) the ``[identity]``
    section and replaces just the one ``key = ...`` line inside it (appending it if absent),
    leaving every other section, key, and comment in the file untouched. The new line carries
    a dated trailing comment (``# identity-kit YYYY-MM-DD[: note]``) — the write IS the audit
    trail; an id that lives only in a chat transcript is an id the next session loses.

    Verifies before writing: the candidate text is parsed with ``tomllib`` and the target key
    must read back exactly ``value``. On any failure (bad TOML, wrong value, disallowed key)
    this raises and the file on disk is **never touched** — the write is all-or-nothing.

    Raises ``ValueError`` for: an unsafe/malformed ``key`` (must be ``identity.<writable>``),
    a value containing control characters, or a post-write verify mismatch. Raises
    ``FileNotFoundError`` if ``path`` does not exist and ``create`` is not set.
    """
    subkey = _validate_identity_write(key, value, note)

    if not path.is_file():
        if not create:
            raise FileNotFoundError(f"{path} does not exist (pass create=True to make one)")
        text = '[meta]\nsource = "identity-kit"\n\n[identity]\n'
    else:
        text = path.read_text(encoding="utf-8")

    date = now or datetime.now(UTC).strftime("%Y-%m-%d")
    comment = f"  # identity-kit {date}" + (f": {note}" if note else "")
    new_line = f"{subkey} = {_toml_scalar(value)}{comment}"

    header_match = _IDENTITY_HEADER_RE.search(text)
    if header_match is None:
        # No [identity] table at all — append a fresh one at EOF.
        sep = "" if text.endswith("\n") or not text else "\n"
        new_text = f"{text}{sep}\n[identity]\n{new_line}\n"
    else:
        body_start = header_match.end() + 1  # skip the header line's own newline
        next_header = _SECTION_HEADER_RE.search(text, pos=body_start)
        body_end = next_header.start() if next_header else len(text)
        body = text[body_start:body_end]

        key_line_re = re.compile(rf"^[ \t]*{re.escape(subkey)}[ \t]*=.*$", re.MULTILINE)
        existing = key_line_re.search(body)
        if existing:
            new_body = body[: existing.start()] + new_line + body[existing.end() :]
        else:
            sep = "" if body.endswith("\n") or not body else "\n"
            new_body = f"{body}{sep}{new_line}\n"
        new_text = text[:body_start] + new_body + text[body_end:]

    # Verify BEFORE writing — a bad write must leave the file exactly as it was.
    try:
        parsed = tomllib.loads(new_text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"write would produce invalid TOML: {exc}") from exc
    if lookup(parsed, key) != value:
        raise ValueError(f"post-write verify failed for {key} — file left untouched")

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp{os.getpid()}")
    tmp.write_text(new_text, encoding="utf-8")
    os.replace(tmp, path)


def identity_write_target(profiles_root: Path, profile: str, product: str | None) -> Path:
    """The path :func:`set_identity_value` should target: ``products/<product>/BRAND.toml``
    when ``product`` is given, else ``knowledge/BRAND.toml``.

    Mirrors :func:`gtm_core.paths.resolve_knowledge_file`'s own segment construction (same
    ``_safe_segment`` guards, same layout) but WITHOUT its existence-based fallback — a write
    must land at the path the caller asked for, not wherever a file already happens to exist
    (existence-based fallback is a READ concern: it lets a profile with no product override
    still resolve; a WRITE has to be able to CREATE that override in the first place).
    """
    base = profiles_root / _safe_segment(profile, "profile")
    if product is not None:
        return base / "products" / _safe_segment(product, "product") / BRAND_FILENAME
    return base / "knowledge" / BRAND_FILENAME
