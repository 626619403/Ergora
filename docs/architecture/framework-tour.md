# Follow a workflow from definition to receipt

English · [简体中文](../zh-CN/architecture/framework-tour.md) · [Documentation](../README.md) · [Architecture contract](current.md)

## Freeze the inputs

Choose one of five presets with `ergora workflow presets`. Installation resolves the versioned root, nested workflows, agents and shared Skills. Preview under a grant, inspect the expanded paths and freeze that preview digest. The manifest fixes the input to later admission. [Getting started](../getting-started.md)

## Dispatch a ready leaf

The standalone runner in `agents.graphs` and the Autopilot scheduler both call `graph.kernel.run_window`. The owner first settles finished work, then reserves dependency-ready leaves within the remaining global and ancestor concurrency limits. The original reservation precedes the send. `RENDER_POLICY_V3` places shared resources and task context before the dispatch-specific text. `resource_meter` associates byte counts, headroom, elapsed milliseconds and round index with the attempt.

## Decide the next round

`graph.loop.LoopNode` checks STOP and enforces the original round cap. With a metric target, it checks a finite observation in the requested direction. Experiment cards and falsified constraints carry validated feedback. A Temporal caller can checkpoint, wait and continue under the original deadline. [Bounded rounds](../training/controllers.md)

## Observe a job or experiment

A job node requires a selected job request, shell permission and a tool grant. `runtime.jobs` returns a provider handle for observation, cancellation and artifact reads. The local runner supervises processes. The Kubernetes runner checks the Job UID, Pod identities and deletion. `experiments` additionally owns preparation, runner binding, paired comparisons and archived evidence. A missing acknowledgement requires checking the original operation. [Module map](module-map.md)
