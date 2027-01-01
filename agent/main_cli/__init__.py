"""Headless CLI entrypoint for the brain — for cron skill runs and one-shots.

Usage:
    python -m agent --profile <name> "<prompt>"     # one-shot, streams to stdout
    python -m agent "<prompt>"                       # uses ACTIVE_PROFILE default
    python -m agent --list-profiles                  # print available profiles
    python -m agent --pipeline --profile <name>      # full radar→plan pipeline (cron mode)
    python -m agent --pack <p> --variant <v> --profile <name>          # run a pack graph
    python -m agent --pack <p> --variant <v> --from-node <id> ...      # re-run from a node
    python -m agent --pack <p> --variant <v> --product <slug> ...      # per-product pack: name the product

This path drives a one-shot turn over a persistent ``ClaudeSDKClient`` (via
:func:`agent.session.stream_brain_messages`) with the SAME options
:class:`agent.session.AgentSession` builds. Refused inside hosted tenant runs (TI-R12).


PRD-101 PI-R4.1 Batch 6.10a: the pre-split ``agent/__main__.py`` CLI body became this
package; every name it exposed is re-exported here and by the thin ``agent/__main__.py``
entrypoint, so imports and attribute access are unchanged.
"""

from __future__ import annotations

import argparse as argparse
import asyncio as asyncio
import json as json
import logging as logging
import os as os
import sys as sys
from datetime import UTC as UTC
from datetime import datetime as datetime
from pathlib import Path as Path

from gtm_core import observability as observability
from gtm_core.locks import profile_lock as profile_lock

from .. import permissions as permissions
from .. import profiles as profiles
from ..config import Config as Config
from ..session import build_agent_options as build_agent_options
from ..session import stream_brain_messages as stream_brain_messages
from .cli import _list_profiles as _list_profiles
from .cli import main as main
from .pack import _dispatch_gate_successors as _dispatch_gate_successors
from .pack import _pack_gate_decision as _pack_gate_decision
from .pack import _run_pack as _run_pack
from .parser import _build_parser as _build_parser
from .pipeline import _run_pipeline as _run_pipeline
from .pipeline import _scope_pack_graph as _scope_pack_graph
from .runner import _run_once as _run_once
from .runner import flush_sentry as flush_sentry
from .runner import logger as logger
