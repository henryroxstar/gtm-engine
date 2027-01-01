# Technical SEO Audit Checklist

Use this checklist during Steps 1–4 of `seo-audit`. All numbers and status observations must include `(source, YYYY-MM-DD)`.

---

## 1. Crawlability & Indexation (Fix First)
- **`robots.txt`:** Confirm important product, pricing, comparison, and documentation paths are not accidentally blocked (`Disallow:`). Note explicit bot rules for search and AI crawlers.
- **XML Sitemaps:** Verify `sitemap.xml` returns HTTP 200, lists canonical indexable URLs only (no 3xx/4xx/noindex URLs), and is referenced in `robots.txt`.
- **Indexation Traps:** Check `<meta name="robots" content="noindex">` and `X-Robots-Tag` headers on commercial pages; check staging subdomains for accidental indexation.
- **Canonicals:** Every indexable page should self-canonicalize (or point intentionally to its canonical variant) using absolute `https://` URLs.

## 2. Redirects, Status Codes & CWV
- **4xx / 5xx Errors:** Flag broken internal links (`404`) and server errors (`5xx`) on high-intent pages.
- **Redirect Hygiene:** Collapse multi-hop chains (`A -> B -> C` → `A -> C`), eliminate redirect loops, and use permanent `301` redirects for retired URLs rather than temporary `302`s.
- **Core Web Vitals (CWV):** Evaluate loading speed (LCP — largest content paint), interactivity (INP — interaction to next paint), and visual stability (CLS — cumulative layout shift). Mark as `unverified` if neither Search Console/CrUX nor `chrome` Lighthouse audit data is available.

## 3. On-Page Signals
- **Title Tags:** Unique per URL, primary topic near the front, ~50–60 chars to avoid SERP truncation.
- **Headings:** Single clear `H1` aligned to search intent; logical `H2`/`H3` hierarchy without skipped levels.
- **Duplicate / Thin Pages:** Flag near-duplicate parameterized URLs, empty tag archives, or thin placeholder pages competing with core landing pages.

## 4. Structured Data (JSON-LD) Verification
1. **Preferred:** Inspect rendered DOM via `chrome` MCP (`document.querySelectorAll('script[type="application/ld+json"]')`).
2. **Fallback:** If only static fetch (`firecrawl` / `web_extract`) ran and no JSON-LD appears, report structured data as unverified in plain English (putting `schema-unverified-static-fetch` inside `<details>`).
3. Validate applicable types (`Organization`, `SoftwareApplication`, `FAQPage`, `Article`, `BreadcrumbList`) against visible page copy — never mark up claims absent from the rendered page.
