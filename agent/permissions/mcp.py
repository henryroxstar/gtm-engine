"""Built-in tool allowlist and MCP tool classification (connector allowlists, external-effect leaves)."""

from __future__ import annotations

from gtm_core.sequencer_vocab import (
    DNC_REMOVE_PREFIXES,
    ENROLL_PREFIXES,
    PASSTHROUGH_PREFIXES,
    REPLY_SEND_PREFIXES,
    SEND_STATE_PREFIXES,
    denied_by_vocabulary,
)

from .contexts import in_dnc_context, in_email_context, in_publish_context

# Export surface re-exported by the package barrel; the underscore names are explicitly exported.
__all__ = [
    "Decision",
    "_ALWAYS_ALLOW",
    "_APOLLO_READ_TOOLS",
    "_FIRECRAWL_TOOLS",
    "_ENROLL_PREFIXES",
    "_EXTERNAL_EFFECT_LEAVES",
    "_MCP_CONNECTOR_ALLOWLISTS",
    "_MCP_PREFIX",
    "_REAP_PUBLISH_LEAVES",
    "_SALESHANDY_DNC_LEAVES",
    "_SALESHANDY_ENROLL_LEAVES",
    "_SEND_STATE_PREFIXES",
    "_SEQUENCER_NEVER_PREFIXES",
    "_classify_mcp",
]

Decision = str  # one of: "allow" | "deny" | "escalate"

# --------------------------------------------------------------------------- #
# Built-in (non-Bash) tools
# --------------------------------------------------------------------------- #

#: Built-in tools that are always safe for the content pipeline. Writes/edits are
#: constrained to the working tree by the SDK; the tenant boundary (content/<active>/ only)
#: is enforced by the system prompt + CLAUDE.md, not by withholding the Write tool.
_ALWAYS_ALLOW: frozenset[str] = frozenset(
    {
        "Read",
        "Glob",
        "Grep",
        "LS",
        "NotebookRead",
        "TodoWrite",
        "TodoRead",
        "Task",
        "Write",
        "Edit",
        "MultiEdit",
        "NotebookEdit",
        "WebSearch",
        "WebFetch",  # denied in pack runs and every hosted run (classify_tool + hosted PreToolUse hook);
        # there, mcp__web_extract__extract_page reads pages
        "ExitPlanMode",
        # ── CLI coordination/inspection built-ins ────────────────────────────────────────────
        # These carry no capability of their own: they read output or move local bookkeeping.
        # They are listed because the catch-all for an unrecognised tool is ``escalate``, which the
        # cockpit renders as a deny plus a "🛡 Blocked a tool the brain tried to use" notice. ``Skill``
        # sat in this same blind spot and silently denied every skill run. The image installs the CLI
        # at a PINNED version (Dockerfile ``CLAUDE_CODE_VERSION``) precisely so a rebuild cannot add a
        # new built-in that lands here unreviewed — when bumping that pin, re-check this set.
        "BashOutput",  # reads stdout of a Bash call already classified by this policy
        "Monitor",
        "EnterPlanMode",
        "AskUserQuestion",
        "ToolSearch",
        "TaskCreate",  # Task* = local todo/subtask bookkeeping, no external effect
        "TaskUpdate",
        "TaskList",
        "TaskGet",
        "TaskOutput",
        "TaskStop",
        # Deliberately NOT allowed: SlashCommand (arbitrary command expansion) and
        # KillShell (process termination; routes around the kill/pkill floor).
    }
)

#: Any Model Context Protocol tool. Egress through MCP is the sanctioned path (pinned servers,
#: least-privilege DB role, account-pinned publish webhook), so MCP tools are allowed as a class.

_MCP_PREFIX = "mcp__"

# --------------------------------------------------------------------------- #
# Third-party hosted MCP connectors (AP-02) — the class-allow above has a premise
# --------------------------------------------------------------------------- #
# "MCP tools are allowed as a class" is sound *because* every server in ``build_mcp_servers`` is a
# LOCALLY SPAWNED stdio process whose tool surface cannot change under us between runs. The
# Saleshandy wrapper we author ships no send tool at all, so sending there is **unrepresentable**
# rather than merely forbidden; ``news`` is in-repo too (one read-only ``query`` tool); ``firecrawl``
# is a third-party binary pinned in the Dockerfile, and since a version bump CAN grow its surface,
# its leaves are held to ``_FIRECRAWL_TOOLS`` below rather than to the class-allow; ``google`` is an unpinned placeholder
# (``agent/mcp_config.py``) with send scopes, so for it the guarantee is NOT the surface but the
# connector-agnostic leaf denial below (``send_message``, ``forward``, ``reply``). That premise
# fails for a **vendor-hosted connector** whose tool surface the vendor chooses and changes. Apollo's official hosted MCP is the first such connector: alongside the
# person/company enrichment the ``prospect`` skill wants, it exposes
# ``apollo_emailer_messages_send_now``, ``apollo_emailer_campaigns_approve``, and more — the
# security self-assessment's AP-02 residual carries the dated enumeration, which Apollo
# controls and this comment must not try to mirror. Under a blanket class-allow those are one goal-hijack away from a
# real send, a real CRM write, or a real charge — exactly the structural guarantee the publish gate
# and the Saleshandy wrapper exist to provide.
#
# So for connector families we do not author, the class-allow is replaced by an explicit
# **allowlist**, keyed on the tool *leaf* name (the part after the final ``__``). Keying on the leaf
# rather than the server is deliberate: a claude.ai-authorized connector's server segment is an
# opaque per-user UUID (``mcp__a84f5f15-…__apollo_people_match``), so a server-keyed rule — or a
# declarative ``disallowed_tools`` entry — cannot match it reliably. The leaf is stable across both
# surfaces, so one rule covers the in-repo worker and the hosted connector alike.
#
# Fail-closed by construction: an ``apollo_*`` tool that is not on this list is denied, so a tool
# Apollo *adds* later is denied by default rather than silently inheriting the class-allow.

#: Read/enrich-only Apollo tools the ``prospect`` skill actually needs. Left column is the in-repo
#: worker (``agent/mcp/apollo``); right column is Apollo's hosted OAuth connector, which names the
#: same capabilities differently. Everything absent here — send, approve, sequence/contact/account
#: writes, task writes, label writes, domain and email-account purchase — is denied.
_APOLLO_READ_TOOLS: frozenset[str] = frozenset(
    {
        # in-repo worker (agent/mcp/apollo/server.py)
        "apollo_usage",
        "apollo_person_search",
        "apollo_person_enrich",
        "apollo_bulk_person_enrich",
        "apollo_company_search",
        "apollo_company_enrich",
        "apollo_job_postings",
        # hosted OAuth connector (mcp.apollo.io) — same capabilities, vendor's names
        "apollo_users_api_profile",
        "apollo_usage_stats_credit_usage_stats",
        "apollo_mixed_people_api_search",
        "apollo_people_match",
        "apollo_people_bulk_match",
        "apollo_mixed_companies_search",
        "apollo_organizations_enrich",
        "apollo_organizations_bulk_enrich",
        "apollo_organizations_job_postings",
    }
)

#: The Firecrawl tools the brain may call. The class-allow's premise is that a pinned third-party binary
#: cannot grow a verb, and a version bump is exactly how it grows: `firecrawl-mcp@3.41.0` added
#: people/company enrichment, a paid multi-provider gateway (`alexandria_*`), job search and a
#: vendor-side write (`firecrawl_save_skill`), and dropped `firecrawl_extract`. So the list is the
#: tools the skills use, each a one-shot call the §R2 budget guard checks first. Left off on purpose:
#: the `firecrawl_monitor_*` tools (a monitor spends credits on Firecrawl's own schedule, with no tool
#: call for the guard or the cost ledger to see), and the research, parse and feedback tools no skill
#: uses. Keyed two ways because the new leaves carry no `firecrawl_` prefix: by the `firecrawl_` leaf
#: prefix (any server, as for Apollo) and by the server segment of the server we spawn (`firecrawl`, or
#: `plugin_gtm-engine_firecrawl` through the plugin). A tool a later bump adds is denied until it is
#: added here on purpose.
_FIRECRAWL_TOOLS: frozenset[str] = frozenset(
    {
        "firecrawl_scrape",
        "firecrawl_search",
        "firecrawl_map",
        "firecrawl_crawl",
        "firecrawl_check_crawl_status",
        "firecrawl_agent",
        "firecrawl_agent_status",
        "firecrawl_interact",
        "firecrawl_interact_stop",
    }
)

#: Leaf-name prefix ⇒ the only leaves allowed under it. A tool whose leaf starts with a key here is
#: allowed **only** if it is in that key's set; the blanket MCP class-allow does not apply to it.
_MCP_CONNECTOR_ALLOWLISTS: dict[str, frozenset[str]] = {
    "apollo_": _APOLLO_READ_TOOLS,
    "firecrawl_": _FIRECRAWL_TOOLS,
}

# --------------------------------------------------------------------------- #
# External-effect leaf denial — publish/schedule/write on ANY connector (§R7)
# --------------------------------------------------------------------------- #
# The prefix-allowlist above solves Apollo because every Apollo leaf is namespaced (``apollo_*``),
# so one prefix key selects the family. **That mechanism cannot express a Buffer rule.** Buffer's
# leaves carry no vendor prefix at all — they are bare verbs (``create_post``, ``edit_post``,
# ``get_account``) — so there is nothing to key a family allowlist on, and the server segment is an
# opaque per-user UUID on the hosted/claude.ai surface (the same reason the Apollo rule is
# leaf-keyed). What is left is a denylist on the *verb*.
#
# Denying the bare verb across **every** connector is deliberate, not collateral damage:
# ``create_post`` on any social connector is a publish, and publishing is not a capability the brain
# holds. The brain emits the exact bytes inside ``⟦GATE:publish⟧`` and Python
# (``agent/publish.py``) makes the call after the operator approves — the destination is pinned
# server-side and is not representable in brain output. A connector that hands the brain a direct
# publish route would dissolve that guarantee, whatever the vendor named it.
#
# **Scheduling is publishing with a delay and does not get a weaker gate** — hence ``create_post``
# is denied even though Buffer "only" queues it.

#: Leaf names that reach outside the system — publish, schedule, link an account, or write to a
#: third-party surface. Checked before every other MCP rule, so a connector cannot re-open one of
#: these by naming it inside an otherwise-allowlisted family.
_EXTERNAL_EFFECT_LEAVES: frozenset[str] = frozenset(
    {
        # ── Buffer: post creation + scheduling, and the arbitrary-GraphQL escape hatches ──────
        "create_post",
        "edit_post",
        "delete_post",
        "create_idea",
        "create_post_template",
        "update_post_template",
        "delete_post_template",
        # ``execute_mutation`` is arbitrary writes. ``execute_query`` is denied too: GraphQL
        # separates query from mutation *by convention*, and whether this server rejects a mutation
        # string passed to the query tool is unverified — and unverifiable without performing a real
        # external write. The domain read tools (get_account / list_channels / list_posts /
        # get_aggregated_post_metrics) cover everything the outcomes loop needs, so the arbitrary
        # surface buys nothing and is the one place behaviour cannot be bounded. Fail closed.
        "execute_mutation",
        "execute_query",
        # ── Higgsfield: direct-to-platform publish + account linking ──────────────────────────
        "tiktok_publish",
        "tiktok_prepare_publish",
        "tiktok_connect",
        "tiktok_reconnect",
        # ── Higgsfield: website publish. Same invariant, found while wiring the two above —
        #    these push a live public artifact, so leaving them on the class-allow while denying
        #    ``create_post`` would be incoherent. No skill references any of them.
        "create_website",
        "deploy_website",
        "publish_website",
        "rename_website",
        # Submits an entry to a public contest — an outward-facing post under the account.
        "participate_in_contest",
        # ── Reap: direct-to-platform publish + scheduling + editing a LIVE post ──────────────
        # These three were live-connected and class-allowed via the line-238 fallthrough until
        # this fix — the same architectural hole this block already closes for Buffer and
        # Higgsfield, never applied to Reap. `update_publisher_post` mutates an already-published
        # post in place — the same class as Buffer's `edit_post` above, which is why it is denied
        # alongside the two obvious verbs rather than treated as a lesser "edit".
        # `list_integrations` / `get_publisher_post` / `list_publisher_posts` stay allowed: they
        # only read.
        "publish_clip",
        "schedule_clips",
        "update_publisher_post",
        # ── Saleshandy: lead/prospect enrollment — a PII egress into a real (if paused)
        # sequence (A11). Denied outright, exactly like the Reap publish verbs above: the
        # pack graph's `sequence` node is instructed never to call these, and the deny here
        # is the actual structural guarantee — an instruction the model could ignore or a
        # future skill regression cannot reach Saleshandy. See agent/email_dispatch.py.
        "add_leads_to_sequence",
        "import_prospects_to_sequence",
        # ── Saleshandy: the DNC write (SC9, 2026-09-21). A suppression list is a compliance
        # record, so a brain-initiated write to it is the same class of action as a publish.
        # Admitted only inside `dnc_context()` — see `_SALESHANDY_DNC_LEAVES`.
        "add_dnc_items",
        "create_dnc_list",
        # The REMOVAL verbs, denied with NO admitting context at all — they are absent from
        # all three context leaf-sets, so nothing can ever open them. The in-repo connector
        # exposes none of these, and "we did not build one" is not a guarantee: a hosted or
        # claude.ai Saleshandy connector that exposes `remove_dnc_items` would otherwise be
        # class-allowed, which is exactly how the three Reap publish verbs were reachable
        # until they were named above. Un-suppressing someone who opted out is the one
        # action in this repo with no undo and no legitimate automated caller.
        "remove_dnc_items",
        "delete_dnc_item",
        "delete_dnc_list",
        "update_dnc_list",
        "clear_dnc_list",
        # ── Mail and chat send verbs: connector-agnostic leaf denial (PRD §3.A10, R-16) ────────
        # Audited against the golden rules: the engine never sends email or Slack messages.
        # Leaf denial is connector-agnostic on purpose: verbs like `send_message`, `reply`,
        # and `forward` are denied on any server (Gmail, Outlook, Slack, Saleshandy, etc.)
        # that exposes them. Draft creation and reading remain allowed; the person sends.
        "send_message",
        "forward",
        "reply",
        "slack_send_message",
        "slack_schedule_message",
        "reply_to_email",
        # ── Hosted Saleshandy: account verbs with no automated caller (2026-09-25) ─────────
        # The claude.ai connector exposes these; the in-repo one does not. Buying a domain
        # spends money, and the deletes cannot be undone. Denied with no admitting context.
        # (add_email_accounts_to_sequence is a sequence-staging tool on paused sequences,
        # matching create_sequence / add_sequence_step, and is allowed).
        "purchase_domain",
        "delete_sequence",
        "delete_domain",
        "revoke_domain",
    }
)

#: Leaf PREFIXES that change whether a sequence SENDS. Activating a sequence is sending, and a
#: person does that in the provider's own UI — so these are denied on every connector, in
#: every context, before any category rule runs. Prefixes, not names, because the hosted
#: connector named its verb `update_sequence_status` while our category rule only knew
#: `activate_`/`resume_`, and it was class-allowed for exactly that reason.
_SEND_STATE_PREFIXES: tuple[str, ...] = SEND_STATE_PREFIXES

#: Leaf PREFIXES of the enrolment families. Only the two exact names in
#: ``_SALESHANDY_ENROLL_LEAVES`` are ever admitted (inside ``email_context()``); every other
#: member — the hosted connector's `import_prospects_to_sequence_step`, and whatever variant
#: ships next — is denied by construction. No variant needs admitting: the enrolment
#: dispatcher calls the in-repo HTTP helpers directly, never an MCP tool.
_ENROLL_PREFIXES: tuple[str, ...] = ENROLL_PREFIXES

#: Leaf PREFIXES that take someone off a do-not-contact list, send a reply, or pass any request
#: through to a vendor's whole API. Denied on every connector, in every context, with NO admitting
#: context — and decided before the category branch (PRD S12.1), which used to return `allow` for any
#: leaf outside its four patterns and so admitted `remove_dnc_items` / `reply_to_email` on a connector
#: bound to `~~email_sequencer`.
_SEQUENCER_NEVER_PREFIXES: tuple[str, ...] = (
    DNC_REMOVE_PREFIXES + REPLY_SEND_PREFIXES + PASSTHROUGH_PREFIXES
)

#: Reap verbs that publish, schedule, or edit a live post. Denied everywhere EXCEPT inside
#: an approved publish dispatch (``agent/publish.py`` / ``agent/publish_dispatch.py``), so the
#: brain can never initiate them directly but Python can call them after operator approval.
_REAP_PUBLISH_LEAVES: frozenset[str] = frozenset(
    {
        "publish_clip",
        "schedule_clips",
        "update_publisher_post",
    }
)

#: Saleshandy verbs that enroll a lead/prospect (a PII egress). Denied everywhere EXCEPT
#: inside an approved enrollment dispatch (``agent/email_dispatch.py``), so the brain can
#: never initiate them directly but Python can call them after operator approval — the
#: same shape as ``_REAP_PUBLISH_LEAVES``/``publish_context()``, for a second effect kind.
_SALESHANDY_ENROLL_LEAVES: frozenset[str] = frozenset(
    {
        "add_leads_to_sequence",
        "import_prospects_to_sequence",
    }
)

#: Saleshandy verbs that WRITE to the provider's Do Not Contact list. Denied everywhere
#: EXCEPT inside an approved ``dnc_add`` dispatch (``agent/dnc_dispatch.py``) — the third
#: external effect, same shape as the two above.
#:
#: Note what is NOT here and never will be: a REMOVE verb. The direction is one-way by
#: construction, because nothing in this system may un-suppress a person who opted out.
#: `create_dnc_list` is included because a brain that can create a list can create an empty
#: one and add to that instead of the real one — a suppression write that suppresses nobody.
_SALESHANDY_DNC_LEAVES: frozenset[str] = frozenset(
    {
        "add_dnc_items",
        "create_dnc_list",
    }
)

# Note: `reframe` is a leaf on BOTH the Reap and Higgsfield MCP servers. Both class-allow today —
# no live bug — but this rule is leaf-keyed by design (a claude.ai connector's server segment is an
# opaque per-user UUID), so it cannot distinguish the two vendors. If Reap's `reframe` ever needs
# denying, Higgsfield's would die with it under this mechanism alone.


def _classify_mcp(tool_name: str) -> Decision:
    """Allow an MCP tool as a class, unless it publishes externally or belongs to an
    allowlisted connector family.

    Reap publish/schedule/update verbs are denied by default but allowed inside the
    narrow publish context set by ``agent/publish_dispatch.dispatch_approved_publish``
    — that is the only window where Python (not the brain) may call them after operator
    approval. Saleshandy enrollment verbs (A11) are denied by default the same way,
    allowed only inside the narrow email context set by
    ``agent/email_dispatch.dispatch_approved_enrollment``.

    ``tool_name`` is ``mcp__<server>__<leaf>``; ``<server>`` may itself contain ``__``, so the leaf
    is taken from the **last** separator. Precedence:

    0. A send-state (``_SEND_STATE_PREFIXES``) or enrolment-family (``_ENROLL_PREFIXES``) leaf is
       decided first, on every connector, categorised or not: denied, except the two exact
       enrolment names inside an approved email context.
    1. An external-effect leaf is **denied** outright, on any connector (§R7 publish gate /
       A11 enrollment gate), unless it is a Reap publish verb and we are inside an approved
       publish context, or a Saleshandy enrollment verb and we are inside an approved email
       context.
    2. A leaf matching a family prefix must be on that family's allowlist — else denied (AP-02);
       every leaf of the spawned Firecrawl server must be on ``_FIRECRAWL_TOOLS``.
    3. Otherwise the class-allow applies: MCP is the sanctioned egress path.
    """
    from gtm_core.mcp_categories import (
        CATEGORY_RULES,
        SANCTIONED_UNCATEGORISED_WRITES,
        get_category_for_connector,
        is_write_tool,
    )

    from ..mcp_config import ALL_MCP_SERVER_NAMES

    server_and_leaf = tool_name[len(_MCP_PREFIX) :]
    if "__" in server_and_leaf:
        connector_name = server_and_leaf.rsplit("__", 1)[0]
        leaf = server_and_leaf.rsplit("__", 1)[-1]
    else:
        connector_name = ""
        leaf = server_and_leaf

    # Decided before the category branch, which returns early: a hosted connector has no
    # category (its server segment is an opaque UUID), and a categorised one admitted every
    # `import_prospects_*` in email_context while matching `update_sequence_status` to nothing.
    # A send-state verb is never in `_SALESHANDY_ENROLL_LEAVES`, so it is denied in every context.
    # The never-prefixes (DNC removal, reply send, passthrough) share this line: none of their leaves is
    # in `_SALESHANDY_ENROLL_LEAVES`, so they are denied in every context.
    # `denied_by_vocabulary` adds case/vendor-prefix normalisation and the SHAPE rule (a removing verb plus a
    # do-not-contact noun) that a prefix list cannot express, so a vendor's own wording is caught too.
    if leaf.startswith(
        _SEND_STATE_PREFIXES + _ENROLL_PREFIXES + _SEQUENCER_NEVER_PREFIXES
    ) or denied_by_vocabulary(leaf):
        return "allow" if (leaf in _SALESHANDY_ENROLL_LEAVES and in_email_context()) else "deny"
    cat = get_category_for_connector(connector_name)
    category_governs = bool(
        cat
        and cat in CATEGORY_RULES
        and any(
            leaf.startswith(pat) or leaf == pat for pat in CATEGORY_RULES[cat]["denied_patterns"]
        )
    )
    # The rest of the external-effect leaves (publish, DNC add, mail/chat send) are decided BEFORE the
    # category branch for the same reason: that branch returns early, so a leaf it does not name was
    # allowed on any connector bound to a category. A leaf the category's own deny patterns name keeps
    # that category's context rule (`create_post` inside an approved publish on a social connector).
    if leaf.lower() in _EXTERNAL_EFFECT_LEAVES and not category_governs:
        return (
            "allow"
            if (
                (leaf in _REAP_PUBLISH_LEAVES and in_publish_context())
                or (leaf in _SALESHANDY_ENROLL_LEAVES and in_email_context())
                or (leaf in _SALESHANDY_DNC_LEAVES and in_dnc_context())
            )
            else "deny"
        )

    if cat and cat in CATEGORY_RULES:
        rules = CATEGORY_RULES[cat]
        denied_patterns = rules["denied_patterns"]
        context_name = rules["context"]

        # A DNC write is a write to a COMPLIANCE RECORD. It is denied on every connector,
        # in every category, and is admitted only by its own context — deliberately NOT by
        # the category's, which for the sequencer category is `email_context`. An approved
        # ENROLLMENT must never also authorise a suppression write: the operator approved
        # one set of bytes for one effect, and the three effects are not interchangeable.
        #
        # Checked first inside this branch because the category path returns before the
        # leaf-level `_EXTERNAL_EFFECT_LEAVES` rule below ever runs — the ordering that let
        # `add_dnc_items` through on a categorised connector until SC9.
        if leaf in _SALESHANDY_DNC_LEAVES:
            return "allow" if in_dnc_context() else "deny"

        if denied_patterns:
            is_denied = any(leaf.startswith(pat) or leaf == pat for pat in denied_patterns)
            admitted = (context_name == "email_context" and in_email_context()) or (
                context_name == "publish_context" and in_publish_context()
            )
            # No `dnc_context` clause: no CATEGORY_RULES entry declares that context, and a branch that
            # cannot fire reads as coverage it does not provide. DNC writes are decided above.
            return "deny" if (is_denied and not admitted) else "allow"

        # PRD §4.3 Fail-Closed Default: If a connector is bound to a category
        # but its tools are not yet mapped in the deny declarations, all write/mutation
        # tools from that connector default to denied. Read-only tools default to allowed.
        return "deny" if is_write_tool(leaf) else "allow"

    family = (
        _FIRECRAWL_TOOLS
        if connector_name == "firecrawl" or connector_name.endswith("_firecrawl")
        else next((a for p, a in _MCP_CONNECTOR_ALLOWLISTS.items() if leaf.startswith(p)), None)
    )
    if family is not None:
        return "allow" if leaf in family else "deny"
    if connector_name in ALL_MCP_SERVER_NAMES or leaf in SANCTIONED_UNCATEGORISED_WRITES:
        return "allow"
    return "deny" if is_write_tool(leaf) else "allow"
