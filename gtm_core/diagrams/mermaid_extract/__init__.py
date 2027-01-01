"""Extract a normalized intermediate representation (IR) from Mermaid text.

Trust boundary: this program parses bounded text. It never evaluates, renders,
fetches, or executes Mermaid, JavaScript, URLs, directives, or label content.
Every label and directive value is untrusted data. Click targets and styling are
counted and discarded; retained labels are emitted only as inert text.

Supported grammars are flowchart/graph, sequenceDiagram, stateDiagram-v2, and
erDiagram. Inputs may be .mmd, .mermaid, or Markdown files containing fenced
``mermaid`` blocks.

Usage:
    python3 mermaid_extract.py <file> [--diagram N|all] [--json]
                               [--max-rows N] [--out PATH]

Exit codes: 0 success, 2 unreadable, unsupported, malformed, or over limits.


PRD-101 PI-R4.1 Batch 6.7: the pre-split ``mermaid_extract.py`` monolith became this package;
every name it defined is re-exported here, so ``from gtm_core.diagrams.mermaid_extract import X`` and ``python -m gtm_core.diagrams.mermaid_extract`` are unchanged.
"""

from __future__ import annotations

from .analysis import _has_cycle as _has_cycle
from .analysis import analyze as analyze
from .analysis import shape_family as shape_family
from .cli import _configure_stdout_utf8 as _configure_stdout_utf8
from .cli import main as main
from .cli import select_diagrams as select_diagrams
from .digest import _escape_markdown as _escape_markdown
from .digest import _escape_table as _escape_table
from .digest import digest as digest
from .digest import to_json as to_json
from .edges import _edge_operators as _edge_operators
from .edges import _Operator as _Operator
from .edges import _operator_style as _operator_style
from .model import MAX_EDGES as MAX_EDGES
from .model import MAX_NODES as MAX_NODES
from .model import Diagram as Diagram
from .model import Edge as Edge
from .model import Node as Node
from .model import SourceBlock as SourceBlock
from .model import _fail as _fail
from .parse import FRONTMATTER_MAX_LINES as FRONTMATTER_MAX_LINES
from .parse import SUPPORTED_KINDS as SUPPORTED_KINDS
from .parse import UNSUPPORTED_KINDS as UNSUPPORTED_KINDS
from .parse import _finalize_degrees as _finalize_degrees
from .parse import _frontmatter_end as _frontmatter_end
from .parse import _kind_and_direction as _kind_and_direction
from .parse import _prepared_lines as _prepared_lines
from .parse import parse_block as parse_block
from .parsers import STYLE_DIRECTIVES as STYLE_DIRECTIVES
from .parsers import _discard_nonsemantic as _discard_nonsemantic
from .parsers import _endpoint_group as _endpoint_group
from .parsers import _parse_er as _parse_er
from .parsers import _parse_flowchart as _parse_flowchart
from .parsers import _parse_sequence as _parse_sequence
from .parsers import _parse_state as _parse_state
from .parsers import _state_endpoint as _state_endpoint
from .shapes import EXPANDED_SHAPE_FAMILIES as EXPANDED_SHAPE_FAMILIES
from .shapes import SHAPE_FOR_DELIMITERS as SHAPE_FOR_DELIMITERS
from .shapes import _parse_expanded_attributes as _parse_expanded_attributes
from .shapes import _parse_node_expression as _parse_node_expression
from .shapes import _strip_class_suffix as _strip_class_suffix
from .shapes import classify_shape as classify_shape
from .source import MARKDOWN_SUFFIXES as MARKDOWN_SUFFIXES
from .source import MAX_SOURCE_BYTES as MAX_SOURCE_BYTES
from .source import MERMAID_SUFFIXES as MERMAID_SUFFIXES
from .source import _read_bounded as _read_bounded
from .source import load_blocks as load_blocks
from .text import _logical_statements as _logical_statements
from .text import _split_top_level as _split_top_level
from .text import _statement_complete as _statement_complete
from .text import _top_level_mask as _top_level_mask
from .text import clean_label as clean_label

__all__ = [
    "MAX_SOURCE_BYTES",
    "MAX_NODES",
    "MAX_EDGES",
    "SUPPORTED_KINDS",
    "UNSUPPORTED_KINDS",
    "MARKDOWN_SUFFIXES",
    "MERMAID_SUFFIXES",
    "_configure_stdout_utf8",
    "_fail",
    "Node",
    "Edge",
    "Diagram",
    "SourceBlock",
    "clean_label",
    "_read_bounded",
    "load_blocks",
    "FRONTMATTER_MAX_LINES",
    "_frontmatter_end",
    "_prepared_lines",
    "_kind_and_direction",
    "_top_level_mask",
    "_split_top_level",
    "_statement_complete",
    "_logical_statements",
    "SHAPE_FOR_DELIMITERS",
    "EXPANDED_SHAPE_FAMILIES",
    "classify_shape",
    "_strip_class_suffix",
    "_parse_expanded_attributes",
    "_parse_node_expression",
    "_Operator",
    "_operator_style",
    "_edge_operators",
    "_endpoint_group",
    "STYLE_DIRECTIVES",
    "_discard_nonsemantic",
    "_parse_flowchart",
    "_parse_sequence",
    "_state_endpoint",
    "_parse_state",
    "_parse_er",
    "parse_block",
    "_finalize_degrees",
    "_has_cycle",
    "shape_family",
    "analyze",
    "_escape_markdown",
    "_escape_table",
    "digest",
    "to_json",
    "select_diagrams",
    "main",
]
