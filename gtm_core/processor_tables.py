"""The classification tables behind the generated sub-processor list (`GE-R17`, PRD-081).

Pure data: one :class:`Processor` row for every name the three derivation sources in
:mod:`gtm_core.subprocessors` produce. The rows live in their own module because they are
*prose* — "what tenant data reaches this recipient" is the Art. 28 fact and does not compress
— and the generator plus its three derivations already fill a file of their own. The §R10
ratchet comes down, never up. Named ``processor_tables`` rather than ``subprocessor_tables``
because bandit's B404 blacklist prefix-matches an import name against ``subprocess``, and a
``# nosec`` on a line with no subprocess in it is worse than a clearer name.

Each name is classified exactly once: as a vendor (a sub-processor) or, with a stated reason,
as not one — the operator's own Postgres, the operator's own sidecars, the engine's own shared
secrets, a read that sends nothing out. An unclassified name refuses to render rather than
shipping a list that quietly omits a recipient.

**§R9.** The rows name VENDOR companies, which is the whole point of an Art. 28 artefact. No
tenant, customer, account or person belongs here, and nothing in this module reads
``profiles/`` or ``content/``.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Processor:
    """One classified recipient. ``vendor`` is ``None`` when this is NOT a sub-processor.

    A single row may name SEVERAL vendors, comma-separated, because one egress module can be
    pinned to more than one provider's host. :meth:`vendors` is what the vendor roll-up reads,
    so a vendor named in a row can never be missing from the list above it.
    """

    vendor: str | None
    receives: str

    def vendors(self) -> tuple[str, ...]:
        """The vendors this row names, split out of the comma-separated ``vendor`` field."""
        if not self.vendor:
            return ()
        return tuple(name.strip() for name in self.vendor.split(","))


_OWN_POSTGRES = "The stack's own PostgreSQL, on the operator's host. No third party."
_NEWS_DB = (
    "An operator-provided read-only news database the radar queries; the engine sends it nothing. "
    "Where that database is hosted is deployment configuration and is not knowable from this repo."
)
_SEQUENCER_ROWS = (
    "Prospect rows staged into a PAUSED sequence — name, company, email and the drafted body. "
    "A human activates it in the vendor's own UI (`CLAUDE.md`, email sequencing)."
)
_FCM = "Firebase Cloud Messaging: a registered device token plus the notification title and body."
_R2 = "R2 object storage: published media objects and the artifacts a presigned download serves."
_TELEGRAM = (
    "The operator gate channel: the exact bytes awaiting a publish approval, and run notices."
)


def _relay(url_var: str) -> str:
    return (
        f"The engine's own shared secret for the operator-configured relay at `{url_var}`. "
        "Which service that is, is deployment configuration — the repo pins no default — so no "
        "vendor can be named from the repo."
    )


#: Every name :func:`gtm_core.provider_registry.known_servers` returns, classified once.
PROVIDER_PROCESSORS: dict[str, Processor] = {
    "apollo": Processor(
        "Apollo.io",
        "A prospect's name, employer, title or company domain, to search and enrich; contact "
        "details come back.",
    ),
    "deck": Processor(
        None,
        "The operator's own deck-renderer sidecar on an allow-listed host (`DECK_RENDERER_URL`). "
        "No third party receives the slides.",
    ),
    "firecrawl": Processor(
        "Firecrawl",
        "Public URLs to crawl for onboarding ingest and product research; the page text comes back.",
    ),
    "gemini_image": Processor(
        "Google",
        "Image prompts and any reference images a run names (Generative Language API).",
    ),
    "google": Processor(
        "Google",
        "The tenant's OWN Google Workspace account over OAuth — whatever a run reads or writes "
        "there. BYOK-mandatory: there is no shared account for this provider.",
    ),
    "higgsfield_video": Processor(
        "Higgsfield",
        "Video and image prompts plus the reference media a render is built from.",
    ),
    "judge": Processor(
        "Anthropic",
        "Rendered outreach bodies, which carry a prospect's name, title and company. This role is "
        "pinned to Claude for exactly that reason (model discipline, `CLAUDE.md`).",
    ),
    "news": Processor(None, _NEWS_DB),
    "rocketreach": Processor(
        "RocketReach",
        "A prospect's name and employer, to resolve a verified email address and direct phone.",
    ),
    "saleshandy": Processor("Saleshandy", _SEQUENCER_ROWS),
    "syften": Processor(
        "Syften",
        "Keyword filters only; public community matches come back. Read tools only.",
    ),
    "tts": Processor("ElevenLabs", "Narration script text, to synthesise speech."),
    "vision": Processor("Anthropic", "Images handed to the OCR role, and the text it returns."),
    "web_extract": Processor(
        None,
        "The platform's own keyless, read-only page extractor (PRD-073). No vendor account exists "
        "for it.",
    ),
    "worker": Processor(
        "DeepSeek",
        "Bulk first-draft prompt text, with no customer PII: which stages may run here and which "
        "stay on Claude is fixed by `CLAUDE.md`, Model discipline.",
    ),
}

#: Every key-bearing compose variable, classified once.
COMPOSE_PROCESSORS: dict[str, Processor] = {
    "ANTHROPIC_API_KEY": Processor(
        "Anthropic",
        "The brain and every Claude-pinned role: run prompts, drafted content, and the "
        "customer-PII-bearing stages.",
    ),
    "ANTHROPIC_FALLBACK_API_KEYS": Processor(
        "Anthropic",
        "Spare Claude keys the model relay presents in order when the primary is rate-limited "
        "(PRD-109 FS-R2). Same turns, same recipient as ANTHROPIC_API_KEY — only the credential "
        "changes, and it is held by the relay rather than by any tenant subprocess.",
    ),
    "APOLLO_API_KEY": Processor("Apollo.io", PROVIDER_PROCESSORS["apollo"].receives),
    "BACKEND_JWT_SECRET": Processor(None, "The engine's own bearer-token signing secret."),
    "GTM_PII_HASH_KEY": Processor(
        None,
        "The engine's own keyed-hash key for the one suppression row kept for an erased person "
        "(PRD-081 081-OD-6 b); it never leaves the engine.",
    ),
    "GTM_CF_AIG_TOKEN": Processor(
        "Cloudflare",
        "Bearer for AI Gateway, sent as cf-aig-authorization only to the gateway endpoint, with the "
        "workspace and run id as cf-aig-metadata (PRD-109 FS-R2). The turn's own content already "
        "transits Cloudflare whenever the gateway is the model route; identifiers this coarse are "
        "the same ones the engine already sends Sentry as safe context tags.",
    ),
    "BILLING_SYNC_SECRET": Processor(
        None,
        "The server-to-server secret for the entitlement and wallet sync with the operator's "
        "billing service; no billing vendor is integrated (`CLAUDE.md`, Backend API runtime).",
    ),
    "GTM_METRICS_TOKEN": Processor(
        None,
        "The operator credential for GET /metrics and /health/ready operator detail (PRD-113 M-R5); "
        "internal to the backend API and never sent to any third party.",
    ),
    "CLOUDFLARE_TUNNEL_TOKEN": Processor(
        "Cloudflare",
        "The tunnel that fronts the stack: every inbound request to the hosted API transits it.",
    ),
    "ELEVENLABS_API_KEY": Processor("ElevenLabs", PROVIDER_PROCESSORS["tts"].receives),
    "FIRECRAWL_API_KEY": Processor("Firecrawl", PROVIDER_PROCESSORS["firecrawl"].receives),
    "GEMINI_API_KEY": Processor("Google", PROVIDER_PROCESSORS["gemini_image"].receives),
    "HERMES_PUBLISH_SECRET": Processor(None, _relay("HERMES_PUBLISH_URL")),
    "HIGGSFIELD_API_KEY": Processor("Higgsfield", PROVIDER_PROCESSORS["higgsfield_video"].receives),
    "HIGGSFIELD_API_SECRET": Processor(
        "Higgsfield", "The second half of the same Higgsfield credential."
    ),
    "INSTANTLY_API_KEY": Processor("Instantly", _SEQUENCER_ROWS),
    "LEMLIST_API_KEY": Processor("lemlist", _SEQUENCER_ROWS),
    "MCP_GATEWAY_SECRET": Processor(
        None,
        "The engine's own shared secret between the edge Worker and the hosted MCP server. The "
        "Worker runs on Cloudflare, listed above.",
    ),
    "NEWS_DB_DSN": Processor(None, _NEWS_DB),
    "OAUTH_DCR_SECRET": Processor(
        None, "The engine's own dynamic client-registration secret for MCP clients."
    ),
    "POSTGRES_GTMAPI_PASSWORD": Processor(None, _OWN_POSTGRES),
    "POSTGRES_PASSWORD": Processor(None, _OWN_POSTGRES),
    "REDIS_PASSWORD": Processor(
        None,
        "The stack's own Redis broker on an internal Docker network on the operator's host. No third party.",
    ),
    "PUSH_FCM_SERVICE_ACCOUNT_JSON": Processor("Google", _FCM),
    "R2_ACCESS_KEY_ID": Processor("Cloudflare", _R2),
    "R2_SECRET_ACCESS_KEY": Processor(
        "Cloudflare", "The secret half of the same Cloudflare R2 credential."
    ),
    "RATELIMIT_PROXY_SECRET": Processor(
        None, "The engine's own shared secret with the operator's edge rate-limit rule."
    ),
    "REPLY_SEND_SECRET": Processor(None, _relay("REPLY_SEND_URL")),
    "ROCKETREACH_API_KEY": Processor("RocketReach", PROVIDER_PROCESSORS["rocketreach"].receives),
    "SALESHANDY_API_KEY": Processor("Saleshandy", _SEQUENCER_ROWS),
    "SENTRY_DSN": Processor(
        "Sentry",
        "Error and performance telemetry. Whatever a stack trace, breadcrumb or request tag "
        "happens to carry leaves with it, which is why it is listed rather than treated as infra.",
    ),
    "SIGNUP_GRANT_HMAC_KEY": Processor(
        None,
        "The engine's own dedicated HMAC key for the sign-up grant identity hash "
        "(PRD-101 PI-R3.4); it never leaves the engine.",
    ),
    "SMARTLEAD_API_KEY": Processor("Smartlead", _SEQUENCER_ROWS),
    "SYFTEN_API_KEY": Processor("Syften", PROVIDER_PROCESSORS["syften"].receives),
    "TELEGRAM_BOT_TOKEN": Processor("Telegram", _TELEGRAM),
    "VAULT_KEK": Processor(
        None, "The engine's own key-encryption key for stored tenant credentials."
    ),
}

#: Every file-level module on the §R6 raw-egress allowlist, classified once.
#:
#: This third table is a deliberate WIDENING past the two sources `GE-R17` names, and the reason
#: is the ``reap_upload.py`` row: a vendor with no registry slug *and* no credential in this
#: deployment's compose is invisible to both of them, and that one receives TENANT MEDIA. An
#: Art. 28 artefact that omits a processor holding a tenant's recordings is materially wrong, so
#: the derivation reads a third source and the artefact records the widening.
EGRESS_PROCESSORS: dict[str, Processor] = {
    "agent/gate_notify.py": Processor("Telegram", _TELEGRAM),
    "agent/model_key_relay.py": Processor(
        "Anthropic",
        COMPOSE_PROCESSORS["ANTHROPIC_API_KEY"].receives,
    ),
    # PI-R4.1 Batch 6.10a: agent/publish.py became a package; the relay POST moved with
    # LinkedInPublisher.publish into publisher.py — same classification, retargeted key.
    "agent/publish/publisher.py": Processor(None, _relay("HERMES_PUBLISH_URL")),
    "agent/reply.py": Processor(None, _relay("REPLY_SEND_URL")),
    "agent/voice.py": Processor(
        "ElevenLabs",
        "An operator's own voice note, uploaded for speech-to-text, and cockpit text read back as "
        "speech. Operator transport, not a tenant deliverable; the brain never calls it.",
    ),
    "backend/cimd_fetch.py": Processor(
        None,
        "An unauthenticated GET of a chat app's own public client-metadata document, off unless "
        "`GTM_OAUTH_CIMD_ENABLED=1`. Nothing of the tenant's is sent and only that document comes "
        "back, so the host receives no tenant data.",
    ),
    "backend/oidc.py": Processor(
        None,
        "The public signing keys (JWKS) of an operator-pinned external identity provider: the "
        "engine sends nothing and reads keys. Which IdP that is, is deployment configuration, so "
        "no vendor can be named from the repo.",
    ),
    "backend/operator_notify.py": Processor(
        "Telegram",
        "A gate notice for a workspace the operator switched on: the profile name, the gate's kind "
        "and a link to the run, sent to that workspace's own chat. No gate content.",
    ),
    "backend/push.py": Processor("Google", _FCM),
    "backend/services/integrations_verify.py": Processor(
        "Apollo.io, Instantly, lemlist, RocketReach, Saleshandy, Smartlead, Syften",
        "A BYOK credential check (PRD-045): the tenant's OWN key for that vendor, sent to the "
        "vendor's pinned endpoint as an authenticated read probe. No prospect row travels with it.",
    ),
    "gtm_core/calendly_poll.py": Processor(
        "Calendly",
        "A booking read-back, off unless `CALENDLY_PAT` is set: a time window goes out and "
        "INVITEE DETAIL comes back — a booked meeting's name, email and time.",
    ),
    "gtm_core/dataset_fetch.py": Processor(
        "Vibe Prospecting, Explorium, RocketReach",
        "A provider-issued export URL is fetched and the PROSPECT ROWS behind it land on disk — "
        "names, titles, companies, contact details.",
    ),
    "gtm_core/ingest.py": Processor(
        "Firecrawl",
        "Onboarding and product-research ingest: the public URLs a tenant names, crawled for "
        "page text. Cost-capped, key from env.",
    ),
    "gtm_core/linters/partnership_brief_linter.py": Processor(
        None,
        "The brief gate's optional `--check-links` pass HEADs the public URLs the brief cites "
        "(standards bodies, vendor docs) to check they resolve. No tenant data travels — a HEAD "
        "carries no body — and the hosts are whatever the brief names, so no vendor can be pinned. "
        "Operator-invoked only: a hosted run's operands are allowlisted and the flag refused "
        "(agent/script_exec.py). Relocated from tests/linter/ 2026-11-22 (PI-R4.2), which is when "
        "the §R6 rule first scanned it.",
    ),
    "gtm_core/media_fetch.py": Processor(
        "Higgsfield, HeyGen",
        "A READ of a vendor-signed result URL the vendor itself minted, into the resolved content "
        "root. Nothing of the tenant's goes out; the finished render comes back.",
    ),
    "gtm_core/r2_client.py": Processor("Cloudflare", _R2),
    "gtm_core/reap_upload.py": Processor(
        "Reap, HeyGen",
        "**TENANT MEDIA.** A file from the resolved content root is PUT to a pre-signed upload URL "
        "the provider's own tool minted — a raw screen recording or a finished render, whatever it "
        "depicts and whoever appears in it. This is the row that justifies a third source: a "
        "processor holding a tenant's recordings cannot be left off an Art. 28 list. Which vendors "
        "only this source can see is derived by the generator, never typed here.",
    ),
    "gtm_core/runtime_state_relay_client.py": Processor(
        None,
        "Our own runtime-state relay on the same host, at `GTM_STATE_RELAY_URL` — and nothing else. "
        "The client refuses any URL whose scheme is not `http` or whose host is not `127.0.0.1`, "
        "`localhost` or `::1`, checked before every request, so there is no destination a third "
        "party could be. It carries a per-run HMAC lease and ledger rows, never a database "
        "credential; it exists so a sandboxed child can append ledger rows without being handed "
        "`DATABASE_URL`.",
    ),
    "gtm_core/screen_ui/html_backend.py": Processor(
        None,
        "The operator's own motion-renderer sidecar at `GTM_MOTION_RENDERER_HOST` (loopback or "
        "the internal docker network). The host is operator configuration; no third party "
        "receives the scene.",
    ),
    "gtm_core/signal_events/providers.py": Processor(
        "TheirStack",
        "A hiring-signal query — the companies and role filters a run is looking for — and job "
        "postings come back.",
    ),
    "gtm_core/ssrf_guard.py": Processor(
        None,
        "The guarded transport the keyless `web_extract` provider above uses. Its destination is "
        "the public page a run names, not a vendor account, and it sends nothing but the request.",
    ),
    "mcp_server/server.py": Processor(
        "Anthropic",
        "`draft_post` / `draft_outreach` on the hosted MCP server: the brief, which for outreach "
        "names the recipient, their company and why we are writing. Pinned to Claude for that "
        "reason (`gtm_core/models.toml`, role `mcp_draft`).",
    ),
}
