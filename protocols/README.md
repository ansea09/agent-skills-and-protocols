# FPF-Backed Response Protocols

This directory holds the public FPF-backed response protocol specification (canonical `protocol_revision: "2.0"` in [`../registry.yaml`](../registry.yaml)).

> **Note:** Installed copies of `fpf-work-guide` bundle their own verified protocol snapshot under `references/agent-protocols/` (which may include local extensions such as `2.1-local` documented in [`../docs/adr/0007-fpf-request-classification-and-admission-guard.md`](../docs/adr/0007-fpf-request-classification-and-admission-guard.md)).

## Recommended Reading Order

1. [`00-definitions.md`](00-definitions.md) — boundary definitions for turns, requests, questions, and substantive tasks.
2. [`01-classification.md`](01-classification.md) — choosing between `simple-medium` and `complex` baselines.
3. [`02-routing-table.md`](02-routing-table.md) — selecting the applicable routes for a task.
4. [`03-pattern-use.md`](03-pattern-use.md) — shared pattern selection, 17 conditional routes (`R01`–`R17`), reuse, stopping, and reporting rules.
5. [`04-source-fidelity.md`](04-source-fidelity.md) — conditional source-fidelity check when paraphrasing, mapping statuses, or synthesizing across sources.

## Checklists, SOPs, Templates, And Regressions

- **Checklists:** [`checklists/simple-medium.md`](checklists/simple-medium.md) and [`checklists/complex/00-master.md`](checklists/complex/00-master.md) (`10-intake-scope`, `20-actors-roles-work`, `30-sources-evidence`, `40-reasoning-answer`, `50-final-audit`).
- **SOPs:** [`sop/simple-medium-sop.md`](sop/simple-medium-sop.md) and [`sop/complex-sop.md`](sop/complex-sop.md).
- **Templates:** [`templates/protocol-execution-record.yaml`](templates/protocol-execution-record.yaml) and [`templates/source-fidelity-observation.yaml`](templates/source-fidelity-observation.yaml).
- **Regressions:** [`regressions/source-condition-attribution.md`](regressions/source-condition-attribution.md).
- **Worked examples:** [`../docs/examples.md`](../docs/examples.md).
