"""Read a campaign's compliance settings from the profile's sequencer, normalised, and print them as JSON.

    python -m agent.sequencer_settings_cli --profile P --campaign ID > settings.json
    python -m gtm_core.email_compliance preflight --profile P --normalised-json settings.json ...

The key comes from the process config (never an argument, never echoed). Exit 0 = printed, 2 = the read
failed (a plain sentence on stderr — nothing is printed, so a failed read can never look like a setting).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from agent.config import Config
from agent.sequencer_cfg import active_sequencer, sequencer_key
from gtm_core.sequencer_vocab import is_error, phrase


async def read(profile: str, campaign: str, cfg: Config | None = None) -> dict | str:
    from agent.mcp.sequencer.adapters import get_adapter_class

    cfg = cfg or Config.from_env()
    provider = active_sequencer(cfg, profile)
    noun = phrase(provider, "noun")
    cls = get_adapter_class(provider)
    key = sequencer_key(cfg, provider)
    if cls is None or not key:
        return f"no {noun} API key is configured here, so its settings cannot be read"
    result = await cls(api_key=key).read_settings(campaign)
    if isinstance(result, str):
        return result if not is_error(result) else f"could not read {noun}'s settings: {result}"
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="agent.sequencer_settings_cli")
    ap.add_argument("--profile", required=True)
    ap.add_argument("--campaign", required=True)
    args = ap.parse_args(argv)
    out = asyncio.run(read(args.profile, args.campaign))
    if isinstance(out, str):
        print(out, file=sys.stderr)
        return 2
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
