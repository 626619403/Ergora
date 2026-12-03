# Proposals, Execution, and Gates

English · [简体中文](../zh-CN/concepts/proposals-execution-and-gates.md) · [Documentation](../README.md)

Ergora divides multi-agent work into three separate authorities: proposing changes, executing runs, and approving results. An Agent message alone never approves code or promotes an experiment.

## Three separate authorities

| Stage | Who acts | Authority ceiling | Output produced |
|---|---|---|---|
| 1. Proposal | Read-only specialist Agents | `write: []`, `shell: false`, `formal_execution_authorized: false` | Advisory maps, designs, and review reports (`training-flow-map`) |
| 2. Execution | Registered trusted runner or six-stage executor | Runs only one explicitly approved manifest within fixed budgets | Candidate branches, paired AB/BA runs, and content-addressed evidence bundles |
| 3. Gate and adoption | Independent check + human operator | Reviews archived evidence by exact SHA-256 (`evidence_sha256`) | `ELIGIBLE_FOR_HUMAN_REVIEW` receipt, then explicit human adopt or reject |

```mermaid
flowchart LR
  Prop["1. Proposal (Read-Only Agents)"] -->|"Explicit contract approval"| Exec["2. Execution (Trusted Runner)"]
  Exec -->|"Content-addressed bundle"| Gate["3. Independent Gate (perfctl / trusted checks)"]
  Gate -->|"ELIGIBLE_FOR_HUMAN_REVIEW"| Human["4. Human Decision by exact SHA-256"]
  Human -->|"Reject / negative result"| Neg["Retained Archive + negative-results.jsonl"]
```

![Ergora separation of duties and trusted gate terminal demo](../assets/demos/gates-and-contracts.svg)

## Five distinct evidence tiers

Never mix outputs from different evidence tiers. The `demo-opt` journey illustrates all five tiers:

1. **Template contract files**: Unfilled placeholders copied by `ergora workflow templates copy`.
2. **Frozen proposal contract**: Immutable manifest digest (`175e48df...`, `execution_authorized: false`).
3. **Static admission receipt**: `check-input` checks prompt size and permission ceilings without running a model.
4. **Advisory model receipt**: `run-input` plus `run graph leaf` returning a checked `training-flow-map` bound to `source_sha256` and `baseline_sha256` with zero repository edits.
5. **Measured evidence and human adoption**: Synthetic CPU demos (`perfctl.py gate`) prove format and recomputation (`quality_assessment: NOT_EVALUATED`, `promotion_approved: false`). Real GPU promotion requires real paired runs, independent quality checks, and explicit human approval.

## Preserving negative results

Failed runs and rejected optimization candidates stay in retained local archives and `negative-results.jsonl`. Recording why a change failed prevents later rounds and new specialist sessions from repeating dead ends.

## Next reading

- [Turn expert proposals into experiment contracts](../training/proposals.md)
- [Read training evidence and approve exact results](../training/evidence-and-approval.md)
- [Read original evidence and export the exact candidate](../development/evidence-and-export.md)
