# Site Architecture & URL Hierarchy Reference

Canonical single-owner architecture guide (`PRD-093 093-D2`) referenced by `seo-audit` and `seo-keyword-clustering`.

---

## 1. Core Hierarchy Rules
- **3-Click Reachability:** Commercial, comparison, pricing, and pillar pages should be reachable within 3 clicks from the homepage via HTML navigation or hub links.
- **Flat, Semantic Slugs:** Use lowercase kebab-case nouns (`/solutions/identity-gateway`, `/compare/northwind-vs-redstone`) rather than numeric IDs or deep nested dates.
- **One Intent Per URL:** Never split closely synonymous buyer queries across multiple competing URLs; assign one primary canonical page per intent cluster.

## 2. Standard B2B SaaS Information Architecture

| Section | Typical URL Pattern | Role in Funnel |
|---|---|---|
| Product / Platform | `/product/<capability>` | Core feature & architecture explanation |
| Solutions / Use Cases | `/solutions/<industry-or-use-case>` | ICP-tailored buyer pain & workflow mapping |
| Comparison / Alternatives | `/compare/<brand>-vs-<competitor>` | Bottom-of-funnel (BOFU) evaluation & differentiation |
| Pricing | `/pricing` | Packaging tiers, limits, enterprise CTA |
| Resources / Guides | `/resources/<pillar-slug>` | Hub-and-spoke educational clusters |
| Docs | `/docs/<section>/<topic>` | Technical onboarding & agent/crawler extractability |

## 3. Canonical, Hreflang & Migration Guardrails
- **Trailing Slash & Host Consistency:** Enforce one canonical host (`www` vs apex) and one trailing-slash convention via `301` redirects.
- **Hreflang (Multi-Locale):** Pair reciprocal `hreflang` annotations (including `x-default`) across localized variants; never point `hreflang` to a `noindex` or redirected URL.
- **URL Consolidation:** When merging cannibalizing pages, pick the strongest canonical URL (backlinks + historical conversions), `301` redirect retired URLs to it, update all internal links directly to the survivor, and remove retired URLs from XML sitemaps.
