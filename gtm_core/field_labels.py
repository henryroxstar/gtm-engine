"""The plain label and help line of every field a person fills in (client-app issue 177).

One entry per field. The same field is declared by several packs (``brand_name`` is in six
``packs/*/inputs.toml``), so the wording is here once instead of being copied into each file, where
the copies would drift. A field declared without an entry here fails
``tests/contracts/test_field_labels.py``, and so does wording that shows a file name, a command or an
internal key. The company card's own fields are in ``agent/onboard/card_fields.py``.

Keys are the identifiers the API already sends (a settings key, a knowledge topic, a context name, a
provider). They never change here; only what a person reads does.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Copy:
    label: str
    help: str

    def as_dict(self) -> dict[str, str]:
        return {"label": self.label, "help": self.help}


#: Values asked for when work starts (``[[settings]]``), plus ``profile``: the name readiness uses for
#: a company whose setup never finished, and ``email_tool``, which company settings lets a person change.
SETTINGS: dict[str, Copy] = {
    "brand_name": Copy(
        "Brand name", "The company name readers see. Usually the same as your company name."
    ),
    "account": Copy("Company you are contacting", "The name of the company this work is about."),
    "meeting": Copy(
        "Meeting", "What the meeting is about and when it is. Leave empty if there isn't one."
    ),
    "attendees": Copy("Who will be there", "Names and job titles, separated by commas."),
    "monthly_tool_budget_usd": Copy(
        "Monthly budget for paid tools",
        "What the plan should aim to spend each month, in US dollars. It does not cap your spending.",
    ),
    "target_company": Copy("Company to study", "The name of the company you want to learn from."),
    "target_domain": Copy("Website to check", "The address of the site, for example acme.example."),
    "target_markets": Copy(
        "Markets you sell in", "Countries or regions, separated by commas. For example, Singapore."
    ),
    "travel_policy": Copy(
        "Travel rules",
        "What you will spend on a trip and who approves it. Leave empty to skip the cost check.",
    ),
    "profile": Copy("Your company", "Finish setting up your company, then come back to this."),
    "email_tool": Copy("Email tool", "Which tool do you send your email sequences from?"),
}

#: Knowledge topics, by file name without ``.md``. What each one tells the work, in the person's words.
KNOWLEDGE: dict[str, Copy] = {
    "voice": Copy("Your voice", "How should your writing sound?"),
    "voice-bans.txt": Copy("Words you never use", "Which words and phrases should we avoid?"),
    "voice-rules.toml": Copy("Email writing rules", "How long and how direct should emails be?"),
    "voice-video": Copy("Your voice on video", "How do you speak and act on camera?"),
    "company": Copy("What you do", "What does your company do, and where do you sell?"),
    "product": Copy("Your products", "What do you sell, and what is each product for?"),
    "icp-personas": Copy("Who you sell to", "Who buys from you, and what problems do they have?"),
    "icp-scoring.toml": Copy(
        "How prospects are ranked",
        "Which industries, company sizes and markets matter most to you?",
    ),
    "scorecard.toml": Copy(
        "How accounts are scored", "What makes one account better than another?"
    ),
    "buyer-journey": Copy(
        "How your buyers decide", "What makes them start looking, and what do they ask on the way?"
    ),
    "audience-psychology": Copy(
        "What your buyers feel", "What worries them, and what do they believe but rarely say?"
    ),
    "strategic-accounts.toml": Copy(
        "Accounts to hold back", "Which companies should we leave alone unless you say so?"
    ),
    "regulators.toml": Copy(
        "Regulators and public bodies", "Which official bodies should never be treated as buyers?"
    ),
    "role-vocabulary.toml": Copy(
        "Job titles you sell to", "What are your buyers called at the companies you contact?"
    ),
    "commercial/pricing.toml": Copy("Your prices", "What do you charge, and what is included?"),
    "competitors": Copy("Competitors", "Who else could your buyers choose?"),
    "competitors.toml": Copy(
        "Competitors to check against", "Which companies are rivals, so we don't sell to them?"
    ),
    "competitive-positioning": Copy(
        "How you compare", "Where are you stronger than each competitor, and where are you not?"
    ),
    "case-studies": Copy("Customer wins", "Which customers got a result you can talk about?"),
    "outreach-case-studies.txt": Copy(
        "Customers not to name in emails", "Which customer names should stay out of cold emails?"
    ),
    "claims.toml": Copy(
        "What your product can do", "What can you say about it, and what must you never say?"
    ),
    "proof.toml": Copy("Proof", "Which numbers and results back up what you say?"),
    "premise-vocab.toml": Copy(
        "Reasons a buyer needs you", "What would you see at a company that needs your product?"
    ),
    "angles.toml": Copy(
        "Reasons to get in touch",
        "What do you lead with for each kind of buyer, and what proves it?",
    ),
    "hook-matrix": Copy("Opening lines", "Which openings work for each kind of buyer?"),
    "hooks.toml": Copy("Opening lines to test", "Which openings do you want to try in your posts?"),
    "gift-artifacts.txt": Copy(
        "What you offer first", "What useful thing can you give a new buyer for free?"
    ),
    "outreach-banned-stems.txt": Copy(
        "Sentences not to repeat", "Which stock sentences make your emails sound copied?"
    ),
    "shared-phrases.txt": Copy(
        "Phrases you can repeat", "Which product names and phrases are fine in every email?"
    ),
    "send-windows.toml": Copy("When emails go out", "What time of day suits each country?"),
    "outbound-program-defaults": Copy(
        "Your outreach plan", "How many people do you contact, and which groups come first?"
    ),
    "messaging-intake": Copy(
        "Message worksheet", "What do you want to say about your product? Write it in plain words."
    ),
    "inbound-triage-rubric": Copy(
        "How replies are sorted", "Which replies need you first, and which can wait?"
    ),
    "market-scan-config": Copy(
        "What to watch in your market", "Which news sites, topics and companies matter to you?"
    ),
    "web-sweep.toml": Copy(
        "What to search for", "Which words show that a company may need your product?"
    ),
    "kinetic-chains.toml": Copy(
        "Signs a company is ready to buy",
        "Which events, one after another, mean the time is right?",
    ),
    "content-priority": Copy(
        "What to post about most", "Which topics and goals should your posts focus on this quarter?"
    ),
    "pillars": Copy("Topics you are known for", "What do you want people to know you for?"),
    "social-tuning": Copy("How you post on each network", "What works for you on each network?"),
    "brand-notes": Copy("Your look", "What are your colors, fonts and logo rules?"),
    "brand.toml": Copy("Brand settings", "Which colors, fonts and logos should designs use?"),
    "deck-composer": Copy("How your slides look", "What should every slide deck of yours follow?"),
    "partner-program": Copy(
        "Working with partners", "What do you offer partners, and what do they do?"
    ),
    "security-answers": Copy(
        "Security answers", "What do you tell customers who ask how you keep data safe?"
    ),
    "refresh": Copy("Keeping this up to date", "How often should each part be checked again?"),
}

#: Topics kept one file per subject, where the file name is the tenant's own.
KNOWLEDGE_FOLDERS: dict[str, Copy] = {
    "industry": Copy("Industry notes", "What is different about selling to this industry?"),
    "use-cases": Copy("Use case", "What does a customer use your product for?"),
    "guidance": Copy(
        "Guidance", "What should buyers know before they choose a product like yours?"
    ),
    "adversary-testing": Copy(
        "Security test notes", "What have security tests of your product shown?"
    ),
}

#: Material a person hands to one run (``[[context]]``).
CONTEXT: dict[str, Copy] = {
    "account_context": Copy(
        "What you know about them", "Paste notes, past emails or anything else about this company."
    ),
    "raw_payload": Copy("The reply you received", "The message this work should answer."),
    "source_notes": Copy("Your notes", "Paste what happened with this customer, in any order."),
    "signal_brief": Copy(
        "News to write about", "Paste the news or event you want this post to be about."
    ),
    "page_brief": Copy(
        "What the page should do", "Who is it for, and what should they do after reading it?"
    ),
    "planning_brief": Copy("What you are planning", "What is it, who is it for, and when is it?"),
    "annual_planning_brief": Copy(
        "Your plan for the year", "Your goals, your team and the markets you want to cover."
    ),
    "source": Copy(
        "About the product", "Paste a web address, or the text that describes the product."
    ),
    "account_brief": Copy(
        "What you know about them", "Paste anything you already know about this company."
    ),
    "research_dossier": Copy("Your research", "Paste the research these emails should use."),
    "account_dossier": Copy(
        "Your research on the customer", "Paste what you know about them and what they need."
    ),
}

#: How each connected service writes its own name.
PROVIDER_NAMES: dict[str, str] = {
    "saleshandy": "Saleshandy",
    "instantly": "Instantly",
    "smartlead": "Smartlead",
    "lemlist": "lemlist",
    "apollo": "Apollo",
    "rocketreach": "RocketReach",
    "syften": "Syften",
}

_SEQUENCES = "We put your email sequences here, paused, for you to start."
_WHAT_FOR: dict[str, str] = {
    "saleshandy": _SEQUENCES,
    "instantly": _SEQUENCES,
    "smartlead": _SEQUENCES,
    "lemlist": _SEQUENCES,
    "apollo": "We use it to find companies and people to contact.",
    "rocketreach": "We use it to find contact details.",
    "syften": "We use it to find online conversations about what you sell.",
}

#: The key a person pastes for each connected service.
INTEGRATIONS: dict[str, Copy] = {
    provider: Copy(
        f"{name} API key", f"{_WHAT_FOR[provider]} Copy the key from your {name} account."
    )
    for provider, name in PROVIDER_NAMES.items()
}

#: The tables by the ``kind`` a readiness item already carries.
TABLES: dict[str, dict[str, Copy]] = {
    "setting": SETTINGS,
    "knowledge": KNOWLEDGE,
    "context": CONTEXT,
    "integration": INTEGRATIONS,
}

#: What a person is told about a company whose setup never finished.
COMPANY_NOT_SET_UP = "Your company isn't set up yet. Finish setting it up first."


def _topic_copy(topic: str) -> Copy | None:
    """A topic in any spelling the API uses: bare, ``.md``, under ``knowledge/`` or a product."""
    parts = topic.split("/")
    if parts[0] == "products" and len(parts) > 2:
        parts = parts[2:]
    elif parts[0] == "knowledge":
        parts = parts[1:]
    if len(parts) == 2 and parts[0] in KNOWLEDGE_FOLDERS:
        return KNOWLEDGE_FOLDERS[parts[0]]
    return KNOWLEDGE.get("/".join(parts).lower().removesuffix(".md"))


def copy_for(kind: str, name: str) -> dict[str, str]:
    """``{"label", "help"}`` of one field, or ``{}`` when nobody has described it (a topic a person
    named themselves). The caller spreads it, so an undescribed field simply carries neither."""
    found = _topic_copy(name) if kind == "knowledge" else TABLES.get(kind, {}).get(name)
    return found.as_dict() if found else {}


def labelled(item: Mapping[str, str]) -> dict[str, str]:
    """A readiness item (``kind`` and ``name``) with its label and help added."""
    return {**item, **copy_for(item["kind"], item["name"])}


def company_not_set_up(**extra: str) -> dict[str, str]:
    """The one readiness item of a company whose files are not there yet."""
    return labelled({"kind": "setting", "name": "profile", **extra, "reason": COMPANY_NOT_SET_UP})


#: Each list under a pack descriptor's ``inputs``: its readiness kind and the field naming the entry.
_INPUT_LISTS = {
    "settings": ("setting", "key"),
    "knowledge": ("knowledge", "topic"),
    "context": ("context", "name"),
    "integrations": ("integration", "provider"),
}


def label_descriptor(descriptor: dict) -> dict:
    """A pack descriptor with the label and help of every entry of its ``inputs`` added."""
    inputs = descriptor["inputs"]
    for name, (kind, key) in _INPUT_LISTS.items():
        inputs[name] = [{**entry, **copy_for(kind, entry[key])} for entry in inputs[name]]
    return descriptor
