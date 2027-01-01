---
source: manual
refreshed: 2026-10-21
review: 180d
triggers: regulatory-update
---
# Your product and the OWASP agentic threat list — alignment

> **Placeholder.** Every row below is invented to show the shape. Replace the whole table with the
> real risks of the OWASP list and your own honest rating for each, then delete this banner. Until
> you do, a posture page built from this file shows placeholder ratings.

**Purpose:** map what your product does about each risk, for a security reviewer who will interrogate it.
**Product baseline:** name the product and the version this mapping was written against.

> **Shape note.** Placeholder note. Replace with one sentence on what this mapping is and is not,
> for example: it maps risks to product mechanisms, it is not a compliance attestation.

## 1. Coverage at a glance

The posture page reads the first table in this file that has at least two rated rows. Keep the
column order `area | rating | mechanism`, and keep the rating word (Strong, Partial or Enabler) in
the middle cell. Rows with any other rating, such as "Out of scope", are skipped on purpose.

| Risk area | Coverage | Lead mechanism |
|---|---|---|
| **R01 Example risk, replace me** | **Strong** | The mechanism that delivers this control, in one line |
| **R02 Example risk, replace me** | **Partial** | What the product does, and what stays with the customer |
| **R03 Example risk, replace me** | **Enabler** | What the product makes possible; the customer owns the rest |

## 2. Crosswalk — detail per risk

- **R01 Example risk, replace me:** how the control works, what evidence it leaves, and where the
  product's responsibility ends.
- **R02 Example risk, replace me:** the same, for a partly covered risk. Name the part you do not cover.
- **R03 Example risk, replace me:** the same, for a risk the customer mostly owns.
