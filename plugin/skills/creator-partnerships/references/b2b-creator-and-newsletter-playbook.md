# B2B Creator & Newsletter Sponsorship Playbook

Use this reference during Steps 1–3 of `creator-partnerships`.

## 1. B2B Vetting Rubric (Score 1–5 each)

1. **ICP Reader Density:** Do engineering, security, or revenue practitioners matching `icp-personas.md` actively comment or subscribe?
2. **Content Depth:** Technical teardowns, architecture notes, and workflow benchmarks outperform generic motivational threads.
3. **Sponsor Fit & Saturation:** Check the last 4 issues/episodes `(source, YYYY-MM-DD)` — avoid channels running back-to-back direct competitors.
4. **Attribution Readiness:** Supports dedicated UTM links, custom landing pages, or trackable promo codes.

## 2. Tracked-Link ROI Model

| Partner | Format | Est. Cost | Est. Clicks | Target CPL / Demo Goal | Tracking Link Pattern |
|---|---|---|---|---|---|
| `<Partner>` | Newsletter primary / Creator integration | `[verify]` | `[verify]` | `<goal>` | `?utm_source=<slug>&utm_medium=newsletter&utm_campaign=<topic>` |

## 3. 30-Day UTC Angle Cooldown Log

Always normalize timestamps to UTC (`YYYY-MM-DDTHH:MM:SSZ`):
- `delta_days = (current_utc - last_pitched_utc).total_seconds() / 86400`
- `delta_days < 30.0` → **`COOLDOWN_ACTIVE`** (rotate to a distinct angle or defer).
- `delta_days >= 30.0` → **`ELIGIBLE`** (exactly 30.000 days = eligible).
