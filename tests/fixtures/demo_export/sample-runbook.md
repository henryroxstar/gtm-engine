# Implementation runbook: Example Freight Co (sample input)

Fictional input for tests/test_demo_scenario.py. Not a real account.

## Agents and credentials

| Agent | Role | Scopes |
|---|---|---|
| dispatch-agent | Books shipments on a dispatcher's behalf | shipment:read, shipment:book |
| audit-sub | Reads shipments to screen paperwork | shipment:read |

## Tools

| Tool | What it does | Requires |
|---|---|---|
| get_shipment | Read one shipment record | shipment:read |
| book_shipment | Book a carrier for a shipment | shipment:book |

## Validation tests

| Test | Call | Expected |
|---|---|---|
| happy-path | dispatch-agent calls book_shipment | allowed |
| sub-agent-deny | audit-sub calls book_shipment | refused by per-tool policy |
| stranger-deny | no credential, forged credential | refused by the surface policy |
| direct-path | call the upstream without the gateway | refused |

## Capability-coverage matrix

| Capability | Tag | Evidence |
|---|---|---|
| Scoped credentials and caller identity with a requiring policy | Enforced | stranger-deny |
| Per-agent least privilege | Enforced | sub-agent-deny |
| Direct path closed | Enforced | direct-path |
| Audit log of policy decisions | Enforced | log read-back |
| Gateway-to-gateway federation | Design-target | not configured |
