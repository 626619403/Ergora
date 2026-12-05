# Graph execution and experiment data

English · [简体中文](../zh-CN/design/execution-and-data-plane.md) · [Documentation](../README.md) · [Design philosophy](overview.md)

## A bounded body of work

`graph.kernel.run_window` shares scheduling between standalone and checkpointed runs. At each poll the owner settles completions, reserves dependency-ready nodes under the remaining concurrency limits, then dispatches them. `LoopNode` surrounds an acyclic body with a positive round limit. STOP takes precedence. A named metric with an `at_least` or `at_most` target can finish early. Validated experiment cards and falsified constraints carry feedback forward. [Bounded rounds](../training/controllers.md)

## Job and experiment owners

A job tool consumes the selected root request with explicit shell and tool grants. The `JobRunner` protocol exposes `submit`, `observe`, `cancel` and `fetch_artifacts`. Save the handle returned on submission. The local runner supervises the original process tree, while Kubernetes binds observation to the batch Job UID and its Pods. An uncertain submission stays with that identity. Cancellation and confirmed release are separate observations. [Job runners](../delivery/job-runners.md)

`experiments` binds registered inputs and runner configuration, manages submission, execution and cancellation, and reads paired evidence, archives, CPU profiles and selected MLflow records. Approval binds the exact evidence digest. [Experiment evidence](../training/evidence-and-approval.md)

## Leaf measurements

The dispatch receipt's `resource_meter` records wall milliseconds, compiled UTF-8 prompt bytes, headroom and round index. Status aggregates completed attempts, including earlier revisions, and preserves missing measurements as null. The byte count measures prompt size independently of provider tokenization or KV cache hits.
