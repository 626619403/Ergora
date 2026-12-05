# Source boundaries and improvement

English · [简体中文](../zh-CN/design/interfaces-governance-and-rsi.md) · [Documentation](../README.md) · [Design philosophy](overview.md)

## Dependency rules

The [module map](../architecture/module-map.md) lists all 15 responsibility packages. The shared graph kernel schedules work. Project policies, Agent calls, experiment execution and evidence interpretation each remain with their owner. CLI and HTTP handlers call these owners. The runtime and storage packages have zero outgoing dependencies on other Ergora packages. Governance permits four directed cycle edges between agents, development and improvement.

## Adopting a change

A retrospective can prepare a candidate Skill, workflow, memory or documentation change using original evidence. Check the candidate against the selected input, inspect the result, and explicitly adopt it where supported. Future runs freeze the new resource identities. Recover an existing run with its original inputs and budget. [Improvement workflow](../improvement/workflow.md)
