"""Raw provider payload readers: signatures, sequence settings, HTML flattening.

PRD-101 PI-R4.1 Batch 6.6: split from the email_compliance.py monolith; bodies verbatim.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

__all__ = [
    "_load_json",
    "extract_signatures",
    "extract_settings",
    "_TAG_RE",
    "_plain",
]


# --------------------------------------------------------------------------- payload readers


def _load_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def extract_signatures(accounts_payload) -> dict[str, str]:
    """Map ``fromEmail -> signature`` from a raw ``list_email_accounts`` payload.

    Accepts the full response, its ``payload``, or a bare list of accounts, so the agent can pipe
    the tool result through unreshaped.
    """
    node = accounts_payload
    if isinstance(node, dict):
        node = node.get("payload", node)
    if isinstance(node, dict):
        node = node.get("emails", node)
    if not isinstance(node, list):
        raise ValueError("accounts payload: expected a list of email accounts")

    out: dict[str, str] = {}
    for acct in node:
        email = (acct.get("fromEmail") or acct.get("email") or "").strip()
        sig = ""
        for setting in acct.get("settings") or []:
            if str(setting.get("code")) == "signature":
                sig = setting.get("value") or ""
                break
        out[email] = sig
    return out


def extract_settings(settings_payload) -> dict[int, str]:
    """Map ``code -> value`` from a raw ``get_sequence_settings`` payload."""
    node = settings_payload
    if isinstance(node, dict):
        node = node.get("payload", node)
    if isinstance(node, dict):
        node = node.get("settings", node)
    if not isinstance(node, list):
        raise ValueError("settings payload: expected a list of sequence settings")
    return {int(s["code"]): (s.get("value") or "") for s in node if s.get("code") is not None}


_TAG_RE = re.compile(r"<[^>]+>")


def _plain(html: str) -> str:
    """Flatten a signature's HTML to text — tags to spaces, the few entities that show up decoded."""
    text = _TAG_RE.sub(" ", html or "")
    for entity, char in (("&amp;", "&"), ("&nbsp;", " "), ("&#39;", "'"), ("&quot;", '"')):
        text = text.replace(entity, char)
    return re.sub(r"\s+", " ", text).strip()
