# Extractable Answer Blocks and Prompt Portfolio

Use this reference during Steps 4 and 5 of `ai-search-visibility`.

## 1. Extractable Answer-Block Rubric

Audit key product, comparison, and FAQ/resource pages for extractability:
1. **Question-led H2/H3 headings:** Match real buyer queries (e.g., *"How does X handle Y?"*, *"X vs Y for <use case>"*).
2. **40–60 word direct answer:** Immediately below the heading, answer directly before expanding into bullets or caveats.
3. **Structured comparisons:** Markdown/HTML tables with explicit column headers and dated sources beat narrative paragraphs for citation extraction.
4. **Evidence density:** Prefer concrete metrics, supported integrations, and named constraints over vague adjectives.

## 2. `WebSearch` AI-Overview Proxy Protocol

Because Rung-0 does not scrape logged-in ChatGPT/Perplexity/Claude UIs:
- Run `WebSearch` for 5–8 high-intent category, comparison, and "best tool for X" queries.
- Record for each query: `(WebSearch, YYYY-MM-DD)`, top cited domains, whether the target domain appears in top-3 organic/citation slots, and any content gap.
- Mark automated LLM answer share as `unverified` unless an external citation dataset was provided by the operator.

## 3. Operator Prompt-Portfolio Tracking (`ai-search-prompts.toml`)

If `ai-search-prompts.toml` is present in the profile, evaluate against its prompts. If absent, propose a starter table the operator can save into `ai-search-prompts.toml`:

| Prompt ID | Buyer Intent | Target Query | Cited Today? | Priority Page |
|---|---|---|---|---|
| `p-category-1` | Category discovery | `"best <category> for <icp>"` | `(WebSearch, YYYY-MM-DD)` | Homepage / Product |
| `p-compare-1` | Evaluation | `"<brand> vs <competitor>"` | `(WebSearch, YYYY-MM-DD)` | Comparison page |
| `p-howto-1` | Problem-aware | `"how to <solve core problem>"` | `(WebSearch, YYYY-MM-DD)` | Guide / Docs |
