"""The starter files a hosted company gets, without the notes written for whoever runs this repo.

``profiles/_template/knowledge/`` teaches its shape to an operator: module names, commands, file paths.
A hosted customer reads those same files on the setup review screen (client-app issue 177), where none
of it means anything. So the hosted copy leaves out:

- in ``.toml`` and ``.txt`` starters, every ``#`` line, with one plain line in their place saying what the
  file is for;
- in ``.md`` starters, whatever stands between ``<!-- operator -->`` and ``<!-- /operator -->``.

The template keeps all of it, and an operator's own ``profiles/`` tree still gets it verbatim. Only
comments go: ``tests/contracts/test_customer_starters.py`` parses both and compares the data.
"""

from __future__ import annotations

import re

from .field_labels import copy_for

#: The kinds whose ``#`` lines are comments. In Markdown a ``#`` line is a heading.
COMMENTED_SUFFIXES = (".toml", ".txt")

_MARKER = re.compile(r"^<!-- /?operator -->\n", re.MULTILINE)
_OPERATOR_BLOCK = re.compile(
    r"^<!-- operator -->\n.*?^<!-- /operator -->\n", re.MULTILINE | re.DOTALL
)
_BLANK_RUN = re.compile(r"\n{3,}")


def customer_starter(rel: str, text: str) -> str:
    """``text`` of the starter at ``rel`` (under ``knowledge/``) as a hosted company gets it."""
    if not rel.endswith(COMMENTED_SUFFIXES):
        if not _MARKER.search(text):
            return text
        return _BLANK_RUN.sub("\n\n", _OPERATOR_BLOCK.sub("", text)).rstrip("\n") + "\n"
    kept = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    words = copy_for("knowledge", rel)
    header = f"# {words['label']}. {words['help']}" if words else ""
    body = _BLANK_RUN.sub("\n\n", kept).strip("\n")
    return "\n\n".join(part for part in (header, body) if part) + "\n"


def starter_forms(rel: str, text: str) -> tuple[str, ...]:
    """Every form a company may hold of a starter nobody has filled in: the template as it is, the
    hosted copy, and the copy made before the operator markers were added to the template."""
    return text, customer_starter(rel, text), _MARKER.sub("", text)
