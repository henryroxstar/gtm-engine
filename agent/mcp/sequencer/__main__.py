from __future__ import annotations

import argparse

from agent.mcp.sequencer.server import mcp


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="agent.mcp.sequencer",
        description=(
            "Shared sequencer worker MCP server (Instantly, Smartlead, lemlist). Staging and reads "
            "only — no send, activate, resume, reply, or do-not-contact-removal capability."
        ),
    )
    parser.add_argument("--transport", default="stdio", choices=["stdio"])
    parser.parse_args(argv)
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
