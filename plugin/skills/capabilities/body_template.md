# capabilities — what the engine can do and what is connected

Explain what the engine can do and which tools are connected in the founder's words.

## Step 1 — Check technical connectivity

Run the capabilities probe:

```bash
uv run python -m gtm_core.capabilities
```

## Step 2 — Cross-check with session tools

Desktop-side OAuth connectors are invisible to the environment variables checked by the process.
Inspect the tools available in your current session context:
- If a connector tool (e.g. Google, Vibe, Slack, HubSpot) is visible in your active tool list, count it as connected.
- Report the union honestly — never claim a tool is disconnected if you can see its active MCP tools.

## Step 3 — Present what is connected in plain English

State clearly:
1. **Connected tools**: What each tool gives the founder.
2. **Not connected**: Plain instructions on where to connect it (e.g. `Settings → Connectors → Add custom connector`). Never show raw environment variable names.

## Step 4 — Suggest the most useful next steps

Offer the most helpful commands the founder can say right now:
- *"Run my weekly market scan"* — scan market news and competitor signals
- *"Prospect for accounts"* — find and qualify high-fit target buyers
- *"Plan this week's content"* — propose cross-platform posts
- *"Audit our SEO and AI search visibility for [domain]"* — technical SEO + Rung-0 AEO readiness (note: if `openseo` / DataForSEO is connected, warn before paid calls and confirm against the monthly cap; free web fallback is always available)
- *"Write homepage copy"* or *"Review conversion on [URL or draft]"* — draft conversion copy or run a CRO audit
- *"Build a comparison page for [competitor]"* — create an honest, source-dated `<Brand> vs <Competitor>` page
- *"Where do I stand?"* — see current pipeline status and whose move it is
- *"What's my budget?"* — check spend against your monthly cap
- *"Deepen my profile"* — run outside-in ICP, regulator, rival, and intent research staged for approval
- *"Annual territory plan"* — model annual ARR capacity, build cutoffs, pod bottlenecks, and territory tiers
- *"Learn from my new material"* — update company facts from documents or decks
