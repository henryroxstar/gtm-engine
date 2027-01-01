"""Inline structural HTML sanitizer and provenance envelope (PRD-073).

Neutralizes prompt injection payloads (CSS-hidden elements, control sentinels,
zero-width unicode characters) and encloses raw web extraction in a signed
<untrusted_web_data> provenance envelope.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from html.parser import HTMLParser

_HIDDEN_STYLE_RE = re.compile(
    r"(?:display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?![.\d])|font-size\s*:\s*0(?:px|em|rem|pt)?)",
    re.IGNORECASE,
)

_ZERO_WIDTH_RE = re.compile(r"[\u200B-\u200D\uFEFF\u2060\u180E]")

_CONTROL_SENTINEL_RES = [
    re.compile(r"\u27e6GATE:[^\u27e7]*\u27e7"),
    re.compile(r"\u27e6/?POST\u27e7"),
    re.compile(r"\u27e6IDENTITY[^\u27e7]*\u27e7"),
]


class _SanitizingTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.output: list[str] = []
        self._hidden_depth = 0
        self._tag_stack: list[tuple[str, bool]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low_tag = tag.lower()
        is_hidden = False

        if low_tag in ("script", "style", "noscript", "svg", "head"):
            is_hidden = True
        else:
            attr_dict = {k.lower(): (v or "") for k, v in attrs}
            if "hidden" in attr_dict:
                is_hidden = True
            elif attr_dict.get("aria-hidden") == "true":
                is_hidden = True
            elif style := attr_dict.get("style"):
                if _HIDDEN_STYLE_RE.search(style):
                    is_hidden = True

        if is_hidden:
            self._hidden_depth += 1
            self._tag_stack.append((low_tag, True))
        else:
            self._tag_stack.append((low_tag, False))

        if self._hidden_depth == 0:
            if low_tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                level = int(low_tag[1])
                self.output.append(f"\n\n{'#' * level} ")
            elif low_tag in ("p", "div", "tr"):
                self.output.append("\n\n")
            elif low_tag == "li":
                self.output.append("\n* ")

    def handle_endtag(self, tag: str) -> None:
        low_tag = tag.lower()
        # Find matching start tag from top of stack
        for i in range(len(self._tag_stack) - 1, -1, -1):
            s_tag, was_hidden = self._tag_stack[i]
            if s_tag == low_tag:
                if was_hidden and self._hidden_depth > 0:
                    self._hidden_depth -= 1
                self._tag_stack.pop(i)
                break

    def handle_data(self, data: str) -> None:
        if self._hidden_depth == 0:
            self.output.append(data)


def sanitize_and_extract_markdown(html: str, url: str) -> str:
    """Extract clean Markdown from HTML, strip hidden attacks, and wrap in provenance envelope."""
    # 1. First pass extraction with CSS hidden element filter
    parser = _SanitizingTextExtractor()
    parser.feed(html)
    parser.close()
    raw_text = "".join(parser.output)

    # 2. Strip zero-width unicode
    clean_text = _ZERO_WIDTH_RE.sub("", raw_text)

    # 3. Strip control sentinels
    for pat in _CONTROL_SENTINEL_RES:
        clean_text = pat.sub("", clean_text)

    # 4. Normalize whitespace
    lines = [ln.strip() for ln in clean_text.splitlines()]
    # collapse consecutive empty lines
    collapsed: list[str] = []
    for ln in lines:
        if not ln and (not collapsed or not collapsed[-1]):
            continue
        collapsed.append(ln)

    final_content = "\n".join(collapsed).strip()

    # 5. Build signed provenance envelope
    content_sha256 = hashlib.sha256(final_content.encode("utf-8")).hexdigest()
    timestamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    return (
        f'<untrusted_web_data url="{url}" fetched_at="{timestamp}" sha256="{content_sha256}">\n'
        f"{final_content}\n"
        f"</untrusted_web_data>"
    )
