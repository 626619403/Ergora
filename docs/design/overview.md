# Design principles

English · [简体中文](../zh-CN/design/overview.md) · [Documentation](../README.md) · [Framework tour](../architecture/framework-tour.md)

## From a definition to a decision

A versioned definition names its instructions, Skills, inputs and permissions. Preview expands a workflow under a grant. Freezing records the complete manifest and digest that later admission must verify. A leaf can propose an experiment, but launching it requires a registered runner and an explicit request. Adopting a result binds a separate decision to its evidence digest.

## Where to follow the implementation

|Question|Guide|
|---|---|
|What survives a process restart?|[Storage and identity](storage-and-identity.md)|
|Which resources and permissions reach a leaf?|[Composition and prompt rendering](composition-and-definitions.md)|
|How do ready nodes, jobs and bounded rounds run?|[Execution and data](execution-and-data-plane.md)|
|What authorizes work after a lost response?|[Evidence and recovery](authority-evidence-and-handoff.md)|
|Which component owns a change?|[Source boundaries and improvement](interfaces-governance-and-rsi.md)|

The [framework tour](../architecture/framework-tour.md) traces a frozen workflow through the shared execution kernel.
