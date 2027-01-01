# Clustering & Cannibalization Reference

Apply these rules in Steps 2–4 of `seo-keyword-clustering`.

---

## 1. SERP-Overlap Rule (Merge vs. Split)
- **Merge into one page** when two queries share `>= 3` of the top 5 organic URLs (or `>= 5` of the top 10) and expect the same content format.
- **Split into separate pages** when SERP format shifts (e.g., one query returns comparison pages and the other returns API docs) or when buyer stage differs (BOFU evaluation vs TOFU definition).

## 2. Cannibalization Resolution Matrix

| Symptom | Resolution | Execution Check |
|---|---|---|
| Two overlapping posts target the same keyword; one has stronger backlinks/conversions | **Consolidate (`301`)** | Merge unique sections into the stronger survivor, `301` redirect the weaker URL, update internal links, and drop retired URL from sitemap |
| Two pages share a broad term but serve different buyer intents (e.g., `/product/gateway` vs `/blog/what-is-gateway`) | **Differentiate** | Tighten H1, title tag, and internal anchor text on each page so commercial vs informational roles do not collide |
| Query parameters or faceted URLs get indexed alongside the clean URL | **Canonicalize** | Add self-referencing canonicals on the clean URL and canonicalize/noindex parameter variants |

## 3. Hub-and-Spoke Internal Linking
- **Hub Page:** Links down to every child spoke using descriptive, intent-matched anchor text.
- **Spoke Pages:** Link back up to the parent hub and laterally to 1–2 closely related sibling spokes — avoid orphan pages with zero internal inlinks.
