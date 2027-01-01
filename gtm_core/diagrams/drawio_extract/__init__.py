#!/usr/bin/env python3
"""Extract a normalized intermediate representation (IR) from a draw.io file.

The deterministic half of the draw.io import flow: this script never makes a
design decision. It decodes whatever draw.io wrote (raw XML, deflate+base64
payloads, PNG/SVG files with an embedded ``mxfile``), flattens the mxGraphModel
into absolute-positioned nodes and edges, and reports structural signals — hubs,
containers, depth, cycles, leaf clusters — that the skill uses to pick a diagram
type and a level of detail.

Usage:
    python3 drawio_extract.py <file.drawio> [--page N|NAME] [--json]
                             [--max-rows N] [--out PATH]

Default output is a compact Markdown digest meant to be read into context.
``--json`` emits the full IR instead (every node, every edge, every style).

Exit codes: 0 ok, 2 unreadable / unsupported input.


PRD-101 PI-R4.1 Batch 6.10a: the pre-split ``drawio_extract.py`` monolith became this
package; every name it exposed is re-exported here, so ``from gtm_core.diagrams.drawio_extract import X``
and ``gtm_core.diagrams.drawio_extract.<name>`` attribute access are unchanged.
"""

from __future__ import annotations

import argparse as argparse
import base64 as base64
import html as html
import json as json
import re as re
import struct as struct
import sys as sys
import zlib as zlib
from dataclasses import asdict as asdict
from dataclasses import dataclass as dataclass
from dataclasses import field as field
from pathlib import Path as Path
from typing import Any as Any
from typing import NoReturn as NoReturn
from urllib.parse import unquote as unquote

# Element is a pure in-memory constructor (no parsing), so it carries no XXE surface; the actual
# untrusted-input parse entry points go through defusedxml in decode.py.
from xml.etree.ElementTree import Element as Element  # nosemgrep: use-defused-xml  # nosec B405

from defusedxml import ElementTree as ET

from .analyze import _aligned as _aligned
from .analyze import _has_cycle as _has_cycle
from .analyze import analyze as analyze
from .cli import main as main
from .decode import MAX_INPUT_BYTES as MAX_INPUT_BYTES
from .decode import MAX_XML_BYTES as MAX_XML_BYTES
from .decode import PNG_MAGIC as PNG_MAGIC
from .decode import PayloadTooLarge as PayloadTooLarge
from .decode import _configure_stdout_utf8 as _configure_stdout_utf8
from .decode import _decompress_limited as _decompress_limited
from .decode import _fail as _fail
from .decode import _inflate as _inflate
from .decode import _png_embedded_xml as _png_embedded_xml
from .decode import _reject_unsafe_xml as _reject_unsafe_xml
from .decode import _svg_embedded_xml as _svg_embedded_xml
from .decode import load_mxfile as load_mxfile
from .model import Edge as Edge
from .model import Node as Node
from .model import Page as Page
from .model import _num as _num
from .model import parse_file as parse_file
from .model import parse_page as parse_page
from .render import _escape_inline as _escape_inline
from .render import _escape_markdown as _escape_markdown
from .render import _escape_table as _escape_table
from .render import _fold_lines as _fold_lines
from .render import digest as digest
from .render import page_bounds as page_bounds
from .render import select_pages as select_pages
from .render import to_json as to_json
from .shapes import BR_RE as BR_RE
from .shapes import SHAPE_FAMILIES as SHAPE_FAMILIES
from .shapes import SHAPE_KEYS as SHAPE_KEYS
from .shapes import TAG_RE as TAG_RE
from .shapes import classify_shape as classify_shape
from .shapes import clean_label as clean_label
from .shapes import parse_style as parse_style
from .shapes import shape_family as shape_family
