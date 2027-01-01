---
source: manual
refreshed: 2026-10-21
review: 180d
triggers: regulatory-update
---
# Standards landscape — overview

> **Placeholder.** Replace this file with a short index of the security, privacy and AI-governance
> frameworks your buyers ask you to map against. Delete this banner when you do.

Buyers usually ask how your product's controls map to a framework. A good answer names the
framework, shows one control, one decision and one piece of evidence, and says plainly what the
product does not cover.

## What lives in this folder

- **This file** — the landscape: which frameworks matter to your buyers, in which markets, and why.
- **One page per framework** — how your product maps to it. Each holds a table of
  `| area | rating | mechanism |` rows, where the rating is one of **Strong**, **Partial** or
  **Enabler** (the product enables it, the customer owns the rest). The
  OWASP page shows the shape.
- **An introduction to a framework** *(optional)* — for the reader who has not met it.

## Which framework answers which market

Fill in one row per market you sell into. A market with no row falls back to the
jurisdiction-neutral baseline, so name the baseline first.

| Market | Frameworks buyers there expect | Page |
|---|---|---|
| Any (baseline) | OWASP agentic threat list | OWASP |
| *Your market* | *Replace with the frameworks that apply* | *Name of the framework* |

<!-- operator -->
The demo tooling looks for these exact crosswalk filenames, one per framework. The word "gateway"
is part of the name it expects, whatever your product is called. A differently named file is not
found, and that market silently falls back to the baseline:

`nist-gateway-alignment.md`, `owasp-gateway-alignment.md`, `airq-gateway-alignment.md`,
`csa-maestro-gateway-alignment.md`, `enisa-gateway-alignment.md`, `singapore-gateway-alignment.md`,
`uk-gateway-alignment.md`, `uae-difc-gateway-alignment.md`. A primer on a framework is
`NN-<framework>.md`; the numbered prefix keeps the folder in reading order.
<!-- /operator -->

## Honesty rules

- A rating is a product **ceiling**, not an audit result. Say "indicative mapping" wherever it is shown.
- Never rate an area **Strong** unless you can point at the mechanism that delivers it.
- Date every regulatory claim and re-check it against the primary source before it reaches a customer.
