"""``python -m agent.session`` — parity with the pre-split module, which had no CLI block:
running it executed the module top level and exited 0, ignoring argv (the ``--record-cassette``
hint in agent/cassette.py names a mode that was never implemented here)."""

import agent.session  # noqa: F401 — execute the package top level, as the flat module did
