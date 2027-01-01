"""MCP server wiring for the brain (claude-agent-sdk ``mcp_servers`` config).

The plugin already ships its own ``.mcp.json`` (Vibe Prospecting, Apollo, Firecrawl —
the OAuth hosted connectors, plus Firecrawl's baked-npm stdio server).
This module adds the **runtime/infra** MCP servers that depend on secrets the
plugin cannot know about, and it includes each server ONLY when its env is
present — so a partial environment yields a valid, smaller config rather than a
broken one.

"""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from agent.mcp.media_allowance import child_env as media_env
from agent.mcp_stdio_env import stamp_stdio_children
from agent.sequencer_cfg import active_sequencer, sequencer_servers

if TYPE_CHECKING:  # type-hint only; no runtime import cycle
    from .config import Config

#: Sixteen gated servers:
ALL_MCP_SERVER_NAMES: frozenset[str] = frozenset(
    {
        "news",
        "google",
        "worker",
        "vision",
        "judge",
        "gemini_image",
        "higgsfield_video",
        "tts",
        "deck",
        "firecrawl",
        "rocketreach",
        "apollo",
        "saleshandy",
        "sequencer",
        "syften",
        "web_extract",
    }
)


def _with_anthropic_base_url(env: dict[str, str]) -> dict[str, str]:
    base_url = os.environ.get("ANTHROPIC_BASE_URL")
    if base_url:
        env["ANTHROPIC_BASE_URL"] = base_url
    return env


def _worker_present(pkg: str, repo_root: Path) -> bool:
    agent_dir = repo_root / "agent"
    if agent_dir.is_dir():
        rel = pkg.replace(".", "/")
        return (repo_root / rel).is_dir()
    return importlib.util.find_spec(pkg) is not None


def _external_bin_available(cmd: str, cfg: Config) -> bool:
    """In hosted runs (``persist_sessions=False``), register external binaries only if on PATH."""
    if getattr(cfg, "persist_sessions", True) is not False:
        return True
    return shutil.which(cmd) is not None


def _add_web_extract(servers: dict[str, dict]) -> None:
    """PRD-073 / PRD-078 TI-R5 keyless read-only worker (``agent.mcp.web_extract``, tool ``extract_page``).

    An SSRF-guarded GET (``gtm_core.ssrf_guard``: IP-pinned, re-checked on every redirect hop,
    byte-capped), sanitized by ``gtm_core.html_sanitize`` into an ``<untrusted_web_data>`` envelope
    (§R5): the web-read path for pack runs and every hosted run, where built-in ``WebFetch`` is
    denied. It has no paid fallback: a 403/429/503 bot wall is refused with a pointer to the metered
    Firecrawl MCP tool (§R2). The env is EMPTY on purpose: the worker needs no secret, so none is
    handed to it. It ships inside the ``agent`` package (TI-R5; the old ``mcp_servers/`` directory
    was never installed), and is registered only where ``find_spec`` resolves it, so a tree without
    the module gets no server rather than one that fails at spawn. Kill switch
    ``GTM_WEB_EXTRACT_ENABLED``: absent is on; 0/false/off/no is off. The parameter is named
    ``servers`` so the ``servers["<name>"]`` census in ``test_provider_classes.py`` sees it.
    """
    switch = (os.environ.get("GTM_WEB_EXTRACT_ENABLED") or "").strip().lower()
    if switch in {"0", "false", "off", "no"}:
        return
    if importlib.util.find_spec("agent.mcp.web_extract") is None:
        return
    cmd = {"command": sys.executable, "args": ["-m", "agent.mcp.web_extract"], "env": {}}
    servers["web_extract"] = {"type": "stdio", **cmd}


def build_mcp_servers(
    cfg: Config,
    profile: str,
    *,
    run_id: str | None = None,
    allowed_mcp_servers: frozenset[str] | None = None,
) -> dict[str, dict]:
    """Return the claude-agent-sdk ``mcp_servers`` dict for ``(cfg, profile)``.

    Each entry is a server-config dict (``{"type": "stdio", ...}`` or
    ``{"type": "http", ...}``). A server is included ONLY when its backing env is
    present, so callers can rely on key membership to know what's wired.

    ``profile`` is accepted for forward-compatibility (per-profile MCP scoping is
    possible later); today the infra servers are agent-global, so it is unused
    beyond signalling intent.
    """
    servers: dict[str, dict] = {}

    # --- news: read-only Postgres over PROD discovery_items ------------------
    # Read-only Postgres MCP (stdio), connecting directly to the prod DB container on the
    # internal Docker net (bypassing Kong) using the least-privilege DSN. Read-only is enforced at
    # the DB-role level (gtm_ro can only SELECT discovery_items), not just by the server.
    #
    # In-repo (agent/mcp/news), spawned with THIS interpreter like the worker below: it replaced the
    # deprecated `@modelcontextprotocol/server-postgres@0.6.2` npm server (2026-11-25), keeping its one
    # `query` tool. No npm package means no supply-chain pin to keep and no cold `npx` fetch (the
    # 2026-06-27 "Stream closed" radar outage). The DSN travels in env, not argv, so it is not in the
    # process list. Hosted runs (`persist_sessions=False`) never had this server — the npm bin was not
    # in the backend image — and still do not: the news DB is the operator's, not a tenant's. The one
    # exception: a workspace named in `GTM_NEWS_WORKSPACE_IDS` (`news_hosted_ok`; PRD-104 OP-R1).
    if cfg.news_db_dsn and (
        getattr(cfg, "persist_sessions", True) is not False
        or getattr(cfg, "news_hosted_ok", False) is True
    ):
        servers["news"] = {
            "type": "stdio",
            "command": sys.executable,
            "args": ["-m", "agent.mcp.news", "--transport", "stdio"],
            "env": {"NEWS_DB_DSN": cfg.news_db_dsn},
        }

    # --- google: self-hosted Google Workspace CLI-MCP (localhost) -------------
    # Chosen approach (0.14): a self-hosted Google Workspace CLI-MCP bound to
    # localhost, fed the OAuth client_id/secret/refresh_token via env. Least
    # privilege — scopes are granted only where send/write is needed. Runs as a
    # stdio child of the brain (no inbound network surface).
    if cfg.google_oauth:
        env = {
            f"GOOGLE_OAUTH_{k.upper()}": v
            for k in ("client_id", "client_secret", "refresh_token")
            if (v := cfg.google_oauth.get(k))
        }
        servers["google"] = {
            "type": "stdio",
            # PLACEHOLDER command — the exact CLI-MCP binary is finalized in 0.14.
            "command": "google-workspace-mcp",
            "args": ["--transport", "stdio", "--host", "127.0.0.1"],
            "env": env,
        }

    # --- worker: DeepSeek worker (called as a tool, never the brain model) ----
    # The wrapper is in-repo: agent/mcp/worker (a thin FastMCP stdio server over the
    # DeepSeek REST API, pinned to model `deepseek-chat`). It exposes `summarize` /
    # `draft` for bulk first-draft work; Claude (the brain) always reviews the output.
    # We spawn it with THIS interpreter (`sys.executable -m agent.mcp.worker`) so it
    # uses the same Python/venv as the brain and resolves whether the project is
    # pip-installed (container) or run from the checkout (local dev). The API key is
    # passed via env, never on the cmdline.
    if cfg.deepseek_api_key:
        servers["worker"] = {
            "type": "stdio",
            "command": sys.executable,
            "args": ["-m", "agent.mcp.worker", "--transport", "stdio"],
            "env": {
                "DEEPSEEK_API_KEY": cfg.deepseek_api_key,
                # Bill the worker's token cost to the right tenant. The worker writes its
                # OWN cost record to <content_root>/<profile>/costs.jsonl after each call, so
                # cost metering does not depend on the LLM logging it (NIST AU-12). The scoped
                # roots are passed EXPLICITLY, not inherited: a stdio MCP child receives only a
                # safe env allowlist + this dict, so GTM_CONTENT_ROOT/GTM_PROFILES_ROOT set on
                # the CLI subprocess do NOT reach it. Without these, a backend run's
                # per-workspace tree (P3) would not scope the ledger and two tenants sharing a
                # profile name would collide costs.jsonl — cross-tenant billing PII.
                "GTM_CONTENT_ROOT": str(cfg.content_root),
                "GTM_PROFILES_ROOT": str(cfg.profiles_root),
                "GTM_PROFILE": profile,
            },
        }

    # --- vision: Haiku vision worker (cheap image→text OCR, never the brain) ---
    # In-repo wrapper agent/mcp/vision: a thin FastMCP stdio server over the Anthropic
    # Messages API, pinned to model `claude-haiku-5-5` (the cheapest vision-capable
    # Claude). The brain calls `extract_text(image_path)` to read a screenshot — e.g.
    # a LinkedIn reactions list — so the expensive brain model never spends vision
    # tokens; it still reasons over and reviews the returned text. Reuses the platform
    # ANTHROPIC_API_KEY (the brain already needs it), passed via env, never on the
    # cmdline. The worker writes its OWN cost record per call (NIST AU-12).
    if cfg.anthropic_api_key:
        _vision_env = _with_anthropic_base_url(
            {
                "ANTHROPIC_API_KEY": cfg.anthropic_api_key,
                # Scope the worker's costs.jsonl to the run's tree — passed explicitly
                # (stdio MCP children don't inherit these; see the worker block above).
                "GTM_CONTENT_ROOT": str(cfg.content_root),
                "GTM_PROFILES_ROOT": str(cfg.profiles_root),
                "GTM_PROFILE": profile,
            }
        )
        servers["vision"] = {
            "type": "stdio",
            "command": sys.executable,
            "args": ["-m", "agent.mcp.vision", "--transport", "stdio"],
            "env": _vision_env,
        }

    # --- judge: Haiku email judge (per-row send/re-angle scorer, never the brain) ---
    # In-repo wrapper agent/mcp/judge: a thin FastMCP stdio server over the Anthropic
    # Messages API, resolving registry role `judge` (claude-haiku-5-5). The brain calls
    # `score_emails(spec, csv, out)` to score a staged sequence row by row, so the
    # expensive brain model never reads 400 emails itself.
    #
    # Why here and not in gtm_core: a per-row model call from a gtm_core module would be a
    # NEW EGRESS PATH (§R6). Routing it through an MCP server is the same resolution the
    # vision worker used, and adds no allowlist entry. The judge RANKS — the deterministic
    # `account_integrity --require-verdict send` is what refuses a row at enrollment.
    #
    # Judged rows carry prospect PII, so CLAUDE.md's model discipline binds this role to a
    # Claude model. The worker writes its OWN cost record per batch (NIST AU-12) and
    # re-checks the monthly cap before every batch, not once per run.
    #
    # Registered UNCONDITIONALLY, unlike every other worker above, because it is the one
    # with a keyless path: without ANTHROPIC_API_KEY it falls back to the Agent SDK on the
    # host's own auth (an OAuth subscription in a local session) rather than being absent.
    # Gating it on the key the way `vision` is gated would delete the very fallback that
    # exists for the no-key case. The key is still passed when present — that selects the
    # cheaper, per-row API transport (see agent/mcp/judge/scoring.select_backend).
    _judge_env = {
        # Scope the worker's costs.jsonl to the run's tree — passed explicitly
        # (stdio MCP children don't inherit these; see the worker block above).
        "GTM_CONTENT_ROOT": str(cfg.content_root),
        "GTM_PROFILES_ROOT": str(cfg.profiles_root),
        "GTM_PROFILE": profile,
    }
    if cfg.anthropic_api_key:
        _judge_env["ANTHROPIC_API_KEY"] = cfg.anthropic_api_key
    servers["judge"] = {
        "type": "stdio",
        "command": sys.executable,
        "args": ["-m", "agent.mcp.judge", "--transport", "stdio"],
        "env": _with_anthropic_base_url(_judge_env),
    }

    # --- gemini_image: Gemini 3 Pro Image worker (headless image path) ----------
    # In-repo: agent/mcp/gemini_image — FastMCP stdio server over the Google
    # Generative Language REST API, pinned to `gemini-3-pro-image-preview` (= Nano
    # Banana Pro). Exposes `generate_image(prompt, output_path, resolution, aspect_ratio,
    # reference_images)` — the last an ordered list of content-root-confined image paths
    # (2026-09-06). Per-image billing plus a per-reference input fee; cost logged after
    # each successful call (NIST AU-12).
    if cfg.gemini_api_key and _worker_present("agent.mcp.gemini_image", cfg.repo_root):
        servers["gemini_image"] = {
            "type": "stdio",
            "command": sys.executable,
            "args": ["-m", "agent.mcp.gemini_image", "--transport", "stdio"],
            "env": media_env(  # + the operator's per-run allowance (PRD-080 BL-R18)
                {
                    "GEMINI_API_KEY": cfg.gemini_api_key,
                    # Scope the worker's costs.jsonl to the run's tree — passed explicitly
                    # (stdio MCP children don't inherit these; see the worker block above).
                    "GTM_CONTENT_ROOT": str(cfg.content_root),
                    "GTM_PROFILES_ROOT": str(cfg.profiles_root),
                    "GTM_PROFILE": profile,
                }
            ),
        }

    # --- higgsfield_video: Higgsfield DoP Standard worker (headless video path) -
    # In-repo: agent/mcp/higgsfield_video — FastMCP stdio server over the Higgsfield
    # developer REST API (platform.higgsfield.ai), pinned to
    # `higgsfield-ai/dop/standard`. Exposes `generate_video(...)` (non-blocking,
    # returns request_id) and `check_video_status(request_id)`. Both API_KEY and
    # API_SECRET are required; either missing disables this server — fail-closed.
    if (
        cfg.higgsfield_api_key
        and cfg.higgsfield_api_secret
        and _worker_present("agent.mcp.higgsfield_video", cfg.repo_root)
    ):
        servers["higgsfield_video"] = {
            "type": "stdio",
            "command": sys.executable,
            "args": ["-m", "agent.mcp.higgsfield_video", "--transport", "stdio"],
            "env": media_env(
                {
                    "HIGGSFIELD_API_KEY": cfg.higgsfield_api_key,
                    "HIGGSFIELD_API_SECRET": cfg.higgsfield_api_secret,
                    # Scope the worker's costs.jsonl to the run's tree — passed explicitly
                    # (stdio MCP children don't inherit these; see the worker block above).
                    "GTM_CONTENT_ROOT": str(cfg.content_root),
                    "GTM_PROFILES_ROOT": str(cfg.profiles_root),
                    "GTM_PROFILE": profile,
                }
            ),
        }

    # --- tts: ElevenLabs podcast-audio render worker (headless studio→audio) ----
    # In-repo: agent/mcp/tts — FastMCP stdio server over the ElevenLabs TTS REST
    # API. Exposes `render_podcast(script_path, output_path, voice_id)`: strips a
    # podcast-script.md to its spoken prose, chunks it, synthesizes each chunk,
    # concatenates the MP3, and writes one audio file beside the script. Metered
    # per character (NIST AU-12). Operator-gated by UX contract — the brain renders
    # only after the operator approves the script. Gated on the same key the
    # cockpit voice already uses; missing key → server absent (fail-closed).
    if cfg.elevenlabs_api_key:
        servers["tts"] = {
            "type": "stdio",
            "command": sys.executable,
            "args": ["-m", "agent.mcp.tts", "--transport", "stdio"],
            "env": media_env(
                {
                    "ELEVENLABS_API_KEY": cfg.elevenlabs_api_key,
                    "ELEVENLABS_VOICE_ID": cfg.elevenlabs_voice_id,
                    # Scope the worker's costs.jsonl to the run's tree — passed explicitly
                    # (stdio MCP children don't inherit these; see the worker block above).
                    "GTM_CONTENT_ROOT": str(cfg.content_root),
                    "GTM_PROFILES_ROOT": str(cfg.profiles_root),
                    "GTM_PROFILE": profile,
                }
            ),
        }

    # --- deck: Slidev/Playwright/Chromium export sidecar (via mcp__deck__export_deck) -
    # In-repo bridge: agent/mcp/deck — FastMCP stdio server that validates paths and
    # proxies to the deck-renderer HTTP sidecar. The sidecar runs node/npm/npx; the
    # brain does not — _DANGEROUS_PROGRAMS hard-deny floor unchanged (§R8/ASI05).
    # The brain composes slides.md (studio); the sidecar renders it against the
    # Default deck-theme baked into its image — no workspace mount, no compose step.
    # Gated on deck_renderer_url so an environment without the sidecar simply omits
    # the tool and the Phase 1 graceful-fail hand-off in the deck skills takes over.
    if cfg.deck_renderer_url:
        servers["deck"] = {
            "type": "stdio",
            "command": sys.executable,
            "args": ["-m", "agent.mcp.deck", "--transport", "stdio"],
            "env": {
                "DECK_RENDERER_URL": cfg.deck_renderer_url,
                "GTM_CONTENT_ROOT": str(cfg.content_root),
                "GTM_PROFILE": profile,
            },
        }

    # --- firecrawl: web crawling for onboarding ingest + deep product research ---
    # Also the radar's web-sweep fallback (market-scan) when the news DB is stale/empty —
    # so its reliability is on the radar's critical path. BAKED into the image at a PINNED
    # version (Dockerfile `npm install -g firecrawl-mcp@3.41.0`) and invoked by its installed
    # bin, NOT `npx -y`: a cold `npx` fetch hit "Stream closed" at MCP init on 2026-06-27.
    # Supply chain: pinned, no live fetch (OWASP ASI04 / NIST SR-3,SR-4). Keep this version in
    # sync with plugin/.mcp.json. A bump can add tools; only those on `_FIRECRAWL_TOOLS`
    # (agent/permissions/mcp.py) are allowed, so re-check that list against the new tool surface.
    if cfg.firecrawl_api_key and _external_bin_available("firecrawl-mcp", cfg):
        servers["firecrawl"] = {
            "type": "stdio",
            "command": "firecrawl-mcp",
            "args": [],
            "env": {"FIRECRAWL_API_KEY": cfg.firecrawl_api_key},
        }

    # --- rocketreach: contact resolution (verified email/phone + person intent) --
    # In-repo wrapper agent/mcp/rocketreach: a thin FastMCP stdio server over the
    # RocketReach REST API (person/lookup). The `prospect` skill calls it to resolve
    # a scored finalist's verified email + direct phone — the enrichment counterpart
    # to Vibe (discovery + company intent). New egress endpoint api.rocketreach.co
    # (documented in SECURITY-SELF-ASSESSMENT.md §DR/egress); the brain never sees the
    # key. Gated on ROCKETREACH_API_KEY — absent ⇒ server omitted (fail-closed) and the
    # skill falls back to Vibe/web. The worker writes its OWN cost record (finite
    # lookup/"export" count) per resolving call (NIST AU-12).
    if cfg.rocketreach_api_key:
        servers["rocketreach"] = {
            "type": "stdio",
            "command": sys.executable,
            "args": ["-m", "agent.mcp.rocketreach", "--transport", "stdio"],
            "env": {
                "ROCKETREACH_API_KEY": cfg.rocketreach_api_key,
                # Scope the worker's costs.jsonl to the run's tree — passed explicitly
                # (stdio MCP children don't inherit these; see the worker block above).
                "GTM_CONTENT_ROOT": str(cfg.content_root),
                "GTM_PROFILES_ROOT": str(cfg.profiles_root),
                "GTM_PROFILE": profile,
                # Whose vendor account the key is on ("byok" | "house"). Omitted for the
                # single-tenant VPS (None) so the worker keeps its priced legacy behaviour;
                # a tenant config always sets it (backend/session.py).
                **(
                    {"ROCKETREACH_KEY_SOURCE": cfg.rocketreach_key_source}
                    if cfg.rocketreach_key_source
                    else {}
                ),
                # The workspace's allocated share of the pooled key (MM4); absent ⇒ none.
                **(
                    {"ROCKETREACH_MONTHLY_LOOKUP_CAP": str(cfg.rocketreach_monthly_cap)}
                    if cfg.rocketreach_monthly_cap
                    else {}
                ),
            },
        }

    # --- apollo: contact-resolution backstop + company intent (in-repo worker) ---
    # In-repo wrapper agent/mcp/apollo: a thin FastMCP stdio server over the Apollo
    # REST API (people/match, mixed_people/api_search, mixed_companies/search,
    # organizations/enrich, organizations/{id}/job_postings). The `prospect` skill
    # calls it as the LAST paid source in the contact-enrichment waterfall
    # (RocketReach -> Vibe -> Apollo -> web) and as a third buying-intent feed
    # alongside Vibe/Bombora and RocketReach/Intentsify. New egress endpoint
    # api.apollo.io (documented in SECURITY-SELF-ASSESSMENT.md §Apollo egress); the
    # brain never sees the key. Gated on APOLLO_API_KEY — absent ⇒ server omitted
    # (fail-closed) and the skill falls back to Vibe/web. The worker writes its OWN
    # cost record (finite credit count) per metered call (NIST AU-12). Apollo also
    # ships an official OAuth hosted MCP connector, registered separately in
    # plugin/.mcp.json — the skill uses whichever surface a session offers.
    if cfg.apollo_api_key:
        servers["apollo"] = {
            "type": "stdio",
            "command": sys.executable,
            "args": ["-m", "agent.mcp.apollo", "--transport", "stdio"],
            "env": {
                "APOLLO_API_KEY": cfg.apollo_api_key,
                # Scope the worker's costs.jsonl to the run's tree — passed explicitly
                # (stdio MCP children don't inherit these; see the worker block above).
                "GTM_CONTENT_ROOT": str(cfg.content_root),
                "GTM_PROFILES_ROOT": str(cfg.profiles_root),
                "GTM_PROFILE": profile,
                # Whose vendor account the key is on ("byok" | "house"); see the rocketreach block.
                **({"APOLLO_KEY_SOURCE": cfg.apollo_key_source} if cfg.apollo_key_source else {}),
                # The workspace's allocated share of the pooled key (MM4); absent ⇒ none.
                **(
                    {"APOLLO_MONTHLY_CREDIT_CAP": str(cfg.apollo_monthly_cap)}
                    if cfg.apollo_monthly_cap
                    else {}
                ),
            },
        }

    # --- saleshandy: email-sequence staging (in-repo wrapper agent/mcp/saleshandy) --
    # A thin FastMCP stdio server over the Saleshandy REST API (x-api-key auth). The
    # `email-sequence` skill calls it to STAGE a multi-step sequence — create the
    # sequence, add steps/variants/schedule, attach the sending account, and enroll
    # leads — all left PAUSED. New egress endpoint open-api.saleshandy.com (documented in
    # SECURITY-SELF-ASSESSMENT.md); the brain never sees the key. The wrapper exposes
    # STAGING + READ tools ONLY — there is no activate/resume/status/send tool, so the
    # headless brain cannot make Saleshandy send email by construction (the email
    # analogue of the publish gate; a human resumes the sequence in Saleshandy's UI).
    # Gated on SALESHANDY_API_KEY and active_sequencer == "saleshandy" — absent ⇒ server omitted
    # (fail-closed) so a workspace with both keys never spawns two sequencer MCP servers in the same run.
    if cfg.saleshandy_api_key and active_sequencer(cfg, profile) == "saleshandy":
        servers["saleshandy"] = {
            "type": "stdio",
            "command": sys.executable,
            "args": ["-m", "agent.mcp.saleshandy", "--transport", "stdio"],
            "env": {
                "SALESHANDY_API_KEY": cfg.saleshandy_api_key,
                # Parity with the other in-repo workers (scoping vars). The saleshandy
                # wrapper does no cost metering — Saleshandy is a flat subscription, not
                # per-call metered — so these are informational here.
                "GTM_CONTENT_ROOT": str(cfg.content_root),
                "GTM_PROFILES_ROOT": str(cfg.profiles_root),
                "GTM_PROFILE": profile,
            },
        }

    # --- sequencer: Instantly / Smartlead / lemlist staging (in-repo wrapper agent/mcp/sequencer) --
    # One shared FastMCP stdio server; WHICH vendor it speaks to is fixed here by the profile's
    # `email_tool` and the process gets exactly that vendor's key, never another's. It is spawned only
    # when the vendor is admitted on this deployment (GTM_SEQUENCER_PROVIDERS_ENABLED) AND the
    # workspace/VPS holds a key for it. Same invariant as saleshandy: STAGING + READ tools only, no
    # activate/resume/reply/DNC-remove tool, and a per-vendor route allowlist behind every request.
    # Saleshandy keeps its own server above until it moves behind the adapter.
    servers.update(sequencer_servers(cfg, profile))

    # --- syften: community social-listening ingest (in-repo wrapper agent/mcp/syften) --
    # A thin FastMCP stdio server over the Syften JSON API (bearer auth). The
    # `community-signal-analysis` skill calls it to pull recent community matches and read
    # configured filters / settings / quota. New egress endpoint syften.com (documented in
    # SECURITY-SELF-ASSESSMENT.md DR-egress); the brain never sees the key. The wrapper
    # exposes READ tools ONLY — there is no filter-set/write/delete tool, so the brain cannot
    # change Syften configuration by construction (filter changes stay a human dashboard
    # action; the skill only recommends corrected filters). GTM_CONTENT_ROOT + GTM_PROFILE
    # let get_matches persist the raw pull under content/<profile>/community-signals/raw/.
    # Gated on SYFTEN_API_KEY — absent ⇒ server omitted (fail-closed) and the skill falls
    # back to a manual CSV drop.
    if cfg.syften_api_key:
        servers["syften"] = {
            "type": "stdio",
            "command": sys.executable,
            "args": ["-m", "agent.mcp.syften", "--transport", "stdio"],
            "env": {
                "SYFTEN_API_KEY": cfg.syften_api_key,
                # Scope the raw-pull file to the run's tree — passed explicitly (stdio MCP
                # children don't inherit these). No cost metering (flat subscription).
                "GTM_CONTENT_ROOT": str(cfg.content_root),
                "GTM_PROFILES_ROOT": str(cfg.profiles_root),
                "GTM_PROFILE": profile,
            },
        }

    _add_web_extract(servers)

    # What a stdio child cannot inherit: its run id (MM2) and the single-store relay lease
    # (PRD-107 SS-R2). One funnel, in agent/mcp_stdio_env.py, so a server added later cannot miss it.
    stamp_stdio_children(servers, run_id)

    # Forward SSL_CERT_FILE into stdio MCP children when set in dev/test
    # environments so internal TLS mock-vendors certs are trusted by subprocesses.
    ssl_cert = os.environ.get("SSL_CERT_FILE")
    if ssl_cert:
        for srv in servers.values():
            if isinstance(srv, dict) and "env" in srv:
                srv["env"]["SSL_CERT_FILE"] = ssl_cert

    if allowed_mcp_servers is not None:
        servers = {k: v for k, v in servers.items() if k in allowed_mcp_servers}

    return servers


#: The in-repo contact-resolution servers, keyed to the Config field that gates each one above.
CONTACT_SERVERS = {"rocketreach": "rocketreach_api_key", "apollo": "apollo_api_key"}


def configured_contact_servers(cfg: Config) -> tuple[str, ...]:
    """The contact servers this run was handed a key for, so the ones its session must actually start.

    Client issue #337 (run 82e84540): admission saw a RocketReach key, the server was in the config, and
    the brain still reported RocketReach absent — the CLI started the first turn while the server was
    still starting. A stage that resolves contacts waits on these before it spends anything."""
    return tuple(name for name, field in CONTACT_SERVERS.items() if getattr(cfg, field, None))
