# CRO Rubric, Form Friction, and Experiment Scoring

Use this reference during Steps 2 and 3 of `page-cro`.

## 1. The 7-Dimension CRO Rubric (Score 1–5 each)

1. **5-Second Clarity:** Visitor immediately understands what it is, who it serves, and why it matters.
2. **Message Match:** Hero headline echoes the upstream ad, link, or search query that brought the buyer here.
3. **Specificity & Proof:** Claims use concrete numbers, customer names, or mechanisms `(source, YYYY-MM-DD)` rather than vague adjectives.
4. **CTA Clarity:** Primary action is unmistakable, active-verb phrased, and paired with next-step micro-copy (e.g., *"15-min technical walkthrough"*).
5. **Form & Signup Friction:** Every extra field drops completion; flag unnecessary phone/company-size fields, aggressive CAPTCHAs, or missing SSO/work-email explanations.
6. **Objection & Risk Reversal:** Trust signals (SOC 2, customer quote, *"no credit card"*, *"cancel anytime"*) sit directly adjacent to the CTA or pricing tier, not buried in the footer.
7. **Hierarchy & Scannability:** Clear H1 → H2 → H3 progression, short paragraphs, and zero competing primary CTAs above the fold.

## 2. Mode B — Pre-Publish Markdown Draft Review Rules

When reviewing an unpublished `web-copy/*.md` draft:
- Preserve any internal `<details>` provenance table untouched; never move `SHIPPED`/`CONDITIONAL`/`ROADMAP` tags into public copy.
- Return **both**: (a) prioritized CRO critique notes mapped to specific sections, and (b) clean revised Markdown copy blocks that resolve the top blockers.
- Keep all external benchmarks marked `unverified` unless sourced from the active profile.

## 3. Scored A/B Test Backlog (ICE: 1–10 each)

Format each proposed experiment as:
- **Test Name & Location:** e.g., `Pricing Hero Subhead + Risk Reversal`
- **Hypothesis:** *Because [observed friction], changing [element] to [variant] will increase [primary metric].*
- **Primary & Guardrail Metrics:** e.g., Primary = demo request completion; Guardrail = qualified pipeline rate (never optimize raw clicks if lead quality drops).
- **ICE Score:** `Impact (1-10) + Confidence (1-10) + Ease (1-10)` (avg or sum, sorted descending).
- **Low-Traffic B2B Rule:** If monthly page conversions `< 300`, recommend sequential pre/post measurement or qualitative user testing rather than a multi-variant split test that never reaches significance.
