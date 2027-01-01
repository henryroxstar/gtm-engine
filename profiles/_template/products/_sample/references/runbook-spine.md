---
source: manual
refreshed: 2026-10-29
review: 90d
---
# Runbook spine — <Product>

> Template placeholder — replace with your own. The `implementation-runbook` skill reads this file first, every run, for this product, and loads every source it names. It is the product's own runbook rules; the skill itself stays product-agnostic. Without it the skill writes a generic runbook and says so.

Fill in one section per heading the skill uses:

## Control spine
The product's version of: an identity or credential per agent → a gate that verifies it → policy (not a shared secret) → an audit trail. State what is **Enforced**, **Simulated** and **Design-target**, and what the audit trail does *not* guarantee (signed? chained? retained?).

## Sources (Step 1)
The reference files to load, in order of authority (live check → pinned vendor docs → your lab notes → promises → history).

## Mandatory traps
Field-tested failures every runbook must encode as validation or troubleshooting: policies that fail open, config that saves without serving, auth modes that are documented but broken, a direct path that bypasses the gate.

## Inputs, setup order, writing rules
The product-specific inputs to confirm (Step 2), the dependency order of setup (Step 3), and the exact syntax, validation and go-live rules (Step 4).

## Guardrails
Release reality (beta limits, "coming soon"), exact-syntax rules, and honesty limits.
