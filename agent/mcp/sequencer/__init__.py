"""The shared sequencer worker MCP server (FastMCP, stdio) — Instantly, Smartlead, lemlist.

One server, one tool surface, one route allowlist per vendor adapter (``adapters/``). It lets the brain
STAGE a campaign (create it, add steps and variants, a schedule, attach mailboxes) and READ mailboxes,
campaigns, stats, block lists and reply threads. There is deliberately NO tool that activates, resumes,
starts, launches or pauses a campaign, replies to or forwards a message, takes anyone off a do-not-contact
list, or passes a request through to the vendor's API; and the two enrol tools are registered only to
refuse. A person activates in the vendor's own UI.

The vendor's own hosted MCP is never wired on any surface: all of them expose activate, reply and
do-not-contact-remove (lemlist also a generic ``call_api``). See ``docs/prds/2026-10-29-multi-sequencer-*``.

Run it with::

    GTM_SEQUENCER_PROVIDER=instantly GTM_SEQUENCER_API_KEY=… python -m agent.mcp.sequencer --transport stdio
"""
