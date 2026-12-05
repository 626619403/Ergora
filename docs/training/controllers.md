# Bounded experiment rounds

English · [简体中文](../zh-CN/training/controllers.md) · [Documentation](../README.md)

Define a workflow with a proposal Agent, a tool and a feedback Agent. Set `budget.max_rounds` in the Autopilot configuration. Each round runs the frozen DAG. The operator can pause before or after a leaf and inspect its original receipt.

```yaml
loop:
  feedback_node: root/feedback
  metric: samples_per_second
  comparison: at_least
  target: 120
budget:
  max_rounds: 3
```

The selected feedback Agent returns a JSON string in `artifacts.response` with the maps or lists `metrics`, `experiment_cards` and `falsified_constraints`. Each constraint references an experiment card by ID. Subsequent rounds receive the validated cards and constraints in their feedback notes. The run records the boundary decision and retains each completed round. The comparison controls whether another round runs. Measured adoption retains its original evidence checks, required reviews and configured acceptance gate.

A tool node selects `job.local` or `job.k8s`. Bind its `request` port to an operator-supplied root input and grant shell permission in the containing workflow. Autopilot reads the root tool input from `inputs.extra`. A local request contains `command` (literal argv) and `timeout_seconds`. Kubernetes also requires `image`, `namespace` and `context`. Explicitly grant each selected capability with `ergora workflow autopilot start CONFIG --allow-tool job.local`. Graph inspection reads the recorded operation ID and result.

The tool grant freezes a wall-clock deadline for the job graph. Checkpoint waits count against that deadline. When a coordinator is lost, advance or stop the original run to reconcile the retained provider handle. A pending Kubernetes deletion keeps the run stopping until the original Pods drain.

For a registered finite experiment selection, prepare its measured plan with `experiments.consent.create` and confirm its budget and selected executions with `authorize_controller`. Serve the original Temporal queues with `ergora run experiment worker INSTALLATION`. Bind `experiment.selection` to the operator's `selection_id` and `authorization_sha256` at a root input and explicitly grant that capability. The worker advances only after verifying the original measured prefix. A bounded screen or qualified skip retains its own verdict and count. The original workflow ID, attempt, run, deadlines and cleanup owner stay bound to the selection.

[Original finite-controller protocol](https://github.com/inferiorMouse/Ergora/blob/24188dbd/docs/training/controllers.md) · [Experiment evidence](evidence-and-approval.md)
