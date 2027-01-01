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
"""

# PI-R4.1 Batch 6.10a: the CLI body moved into agent/main_cli/ (<=500-LOC
# submodules). This entrypoint stays thin so `python -m agent` and the gtm-agent console
# script (agent.__main__:main) keep working; every pre-split name is re-exported.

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

from agent.main_cli import (
    Config as Config,
)
from agent.main_cli import (
    _build_parser as _build_parser,
)
from agent.main_cli import (
    _dispatch_gate_successors as _dispatch_gate_successors,
)
from agent.main_cli import (
    _list_profiles as _list_profiles,
)
from agent.main_cli import (
    _pack_gate_decision as _pack_gate_decision,
)
from agent.main_cli import (
    _run_once as _run_once,
)
from agent.main_cli import (
    _run_pack as _run_pack,
)
from agent.main_cli import (
    _run_pipeline as _run_pipeline,
)
from agent.main_cli import (
    _scope_pack_graph as _scope_pack_graph,
)
from agent.main_cli import (
    build_agent_options as build_agent_options,
)
from agent.main_cli import (
    flush_sentry as flush_sentry,
)
from agent.main_cli import (
    logger as logger,
)
from agent.main_cli import (
    main as main,
)
from agent.main_cli import (
    permissions as permissions,
)
from agent.main_cli import (
    profiles as profiles,
)
from agent.main_cli import (
    stream_brain_messages as stream_brain_messages,
)
from gtm_core import observability as observability
from gtm_core.locks import profile_lock as profile_lock

if __name__ == "__main__":
    raise SystemExit(main())
