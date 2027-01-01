# Pre-Launch Site & GTM QA Checklist

Include relevant checks from this list in Step 3 of `product-launch`:

1. **Product & Docs Accuracy:** Every public claim matches `SHIPPED` behavior; `CONDITIONAL` prerequisites (plan tier, connector, OS) are stated clearly; docs and quickstart examples run cleanly.
2. **Web & Conversion Parity:** Hero CTA routes to the live signup/demo flow, mobile layout renders cleanly, and form confirmation fires a real conversion event on success (not merely on button click).
3. **Search & AI Discovery:** New URLs are indexable (no accidental `noindex`), included in XML sitemap, and linked from navigation or `llms.txt`.
4. **Sales & CS Readiness:** Battlecard/objection notes updated, demo environment seeded, and customer-facing support macros reviewed.
5. **Post-Launch Window (`T+48h` / `T+7d`):** Check error logs, broken links, conversion funnel drop-off, and early customer replies before scaling outbound.
