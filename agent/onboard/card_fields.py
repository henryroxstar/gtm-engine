"""The plain label and help line of every value the company card saves (client-app issue 177).

Keys are paths into the draft ``GET /v1/profiles/{p}/structured`` returns: ``company.name``, and
``icp.personas[].title`` for a value inside a list. ``tests/contracts/test_field_labels.py`` compares
them with ``schemas/profile-draft.schema.json`` and the keys ``card_save`` accepts, so a new card
value without wording fails there. The schema's own ``description`` texts are instructions to the
reader that fills the draft, not words for a person, which is why they are not reused.
"""

from __future__ import annotations

from gtm_core.field_labels import Copy

#: The question each card section asks, by the section keys of ``render.CARD_SECTIONS``.
SECTION_HELP: dict[str, str] = {
    "company": "What does your company do?",
    "voice": "How should your writing sound?",
    "icp": "Who do you sell to?",
    "competitors": "Who else could your buyers choose?",
    "pillars": "What topics do you want to be known for?",
    "brand": "How should your posts and slides look?",
    "offer": "What do you offer a new buyer?",
    "products": "What do you sell?",
}

CARD_FIELDS: dict[str, Copy] = {
    # company
    "company.name": Copy("Company name", "Changing it renames the company everywhere you see it."),
    "company.brand_name": Copy(
        "Brand name", "The name readers see. Usually the same as the company name."
    ),
    "company.description": Copy("What you do", "Two or three plain sentences."),
    "company.markets": Copy(
        "Markets you sell in", "One per line. Leave empty if you sell anywhere."
    ),
    "company.social_handle": Copy("Social handle", "The name you post under. Optional."),
    # voice
    "voice.tone": Copy("Tone", "For example, direct and warm, with short sentences."),
    "voice.principles": Copy("Rules to write by", "At least three, one per line."),
    "voice.ban_list": Copy("Words and phrases never to use", "One per line."),
    "voice.examples": Copy("Examples of your writing", "Paste a few pieces that sound like you."),
    # icp
    "icp.personas": Copy("Buyers", "The people who choose or pay for what you sell."),
    "icp.personas[].title": Copy("Job title", "For example, head of finance."),
    "icp.personas[].pain_points": Copy("Problems they have", "One per line."),
    "icp.personas[].goals": Copy("What they want", "One per line."),
    "icp.verticals": Copy("Industries", "One per line."),
    "icp.company_size": Copy("Company size", "For example, 20-200 employees."),
    # competitors
    "competitors": Copy("Competitors", "Who your buyers compare you with."),
    "competitors[].name": Copy("Name", "The competitor's name."),
    "competitors[].differentiator": Copy(
        "How you are different", "What you do that they don't, in a sentence."
    ),
    "competitors[].bucket": Copy(
        "Kind of competitor", "For example, direct rival or do it yourself. Optional."
    ),
    # pillars
    "pillars": Copy("Topics", "At least two, one per line."),
    # brand
    "brand.palette": Copy("Colors", "Your brand colors, as color codes."),
    "brand.brand_document": Copy("Brand guide", "Where your brand guide is, if you have one."),
    "brand.gradients": Copy("Color blends", "Any blends of colors you use, and in what order."),
    "brand.sub_brand_map": Copy("Product brands", "Which products have a look of their own?"),
    "brand.typography": Copy("Fonts", "Which fonts do you use for headings and for text?"),
    "brand.logo_files": Copy("Logos", "Which logo goes on light and on dark backgrounds?"),
    "brand.mode_default": Copy("Light or dark", "Do your designs use a light or dark background?"),
    "brand.imagery": Copy(
        "Pictures", "What should your pictures look like, and what should they avoid?"
    ),
    "brand.accessibility": Copy(
        "Easy to read", "Any rules you follow so everyone can read your designs."
    ),
    "brand.pronunciation": Copy("How to say your name", "Spell it the way it sounds."),
    "brand.assets_note": Copy("Notes about your look", "Anything else a designer should know."),
    "brand.disclosure_line": Copy(
        "Line for posts made with AI",
        "One line your AI-made posts must carry. For example, Made with AI.",
    ),
    # buyer journey
    "buyer_journey.primary_persona": Copy(
        "Main buyer", "The job title of the buyer these steps describe."
    ),
    "buyer_journey.triggers": Copy(
        "What makes them start looking", "Events that mean a buyer may need you now."
    ),
    "buyer_journey.triggers[].event": Copy("What happens", "For example, they raise new funding."),
    "buyer_journey.triggers[].activates": Copy("Who it matters to", "The buyer's job title."),
    "buyer_journey.triggers[].predicts": Copy(
        "Why it matters", "Why this makes them more likely to buy."
    ),
    "buyer_journey.triggers[].detect_via": Copy(
        "Where you would see it", "For example, a press page or a job advert."
    ),
    "buyer_journey.stages": Copy(
        "Steps to a decision", "What your buyer goes through before they choose."
    ),
    "buyer_journey.stages[].stage": Copy("Step", "For example, comparing options."),
    "buyer_journey.stages[].buyer_question": Copy(
        "What they ask", "The question on their mind at this step."
    ),
    "buyer_journey.stages[].angle": Copy("What to tell them", "The point that moves them forward."),
    "buyer_journey.stages[].proof": Copy("What proves it", "What they need to see to believe you."),
    "buyer_journey.stages[].objection": Copy("What holds them back", "The doubt to answer first."),
    "buyer_journey.stages[].pillar": Copy(
        "Topic that helps", "Which of your topics fits this step?"
    ),
    "buyer_journey.persona_deltas": Copy(
        "Other buyers", "Buyers who decide differently from your main one."
    ),
    "buyer_journey.persona_deltas[].persona": Copy("Job title", "The other buyer's job title."),
    "buyer_journey.persona_deltas[].notes": Copy(
        "What is different", "How they decide, compared with your main buyer."
    ),
    "buyer_journey.operator_confirm": Copy(
        "Please check these", "Our guesses that only you can confirm."
    ),
    # settings a card owns
    "settings.title": Copy("Your job title", "It appears next to your name."),
    "settings.email_signature": Copy("Email sign-off", "The name your emails end with."),
    "settings.segment_mix": Copy(
        "Small and large customers", "Your split, for example 70% startup / 30% enterprise."
    ),
    "settings.language": Copy("Language", "The language you write to customers in."),
    # offers
    "offer_ladder.dream_outcome": Copy("The result buyers get", "What is better once they buy?"),
    "offer_ladder.scope_boundaries": Copy("What you never promise", "One per line."),
    "offer_ladder.touch1_offers": Copy(
        "Free first offers", "Useful things you give a new buyer for nothing."
    ),
    "offer_ladder.touch1_offers[].name": Copy("Name", "What you call this offer."),
    "offer_ladder.touch1_offers[].deliverable": Copy("What they receive", "What you send them."),
    "offer_ladder.touch1_offers[].target_persona": Copy(
        "For which buyer", "The buyer's job title. Optional."
    ),
    "offer_ladder.touch2_stepdown": Copy("A smaller next step", "For example, a free trial."),
    "offer_ladder.internal_quota_bans": Copy("Internal numbers never to mention", "One per line."),
    "offer_ladder.touch3_breakup_framing": Copy(
        "How the last email lets them go", "What you say when they don't reply."
    ),
}
