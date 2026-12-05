# CLI, HTTP and console transport

English · [简体中文](../zh-CN/architecture/interfaces.md) · [Documentation](../README.md)

## Graphical pages and low code

The CLI and HTTP routes dispatch into domain owners. The console displays their returned project revisions, digests, original run IDs and decisions. The packaged ES modules and Cytoscape run locally. The browser can preview role bindings and definitions, display a composition and submit an explicit checkpoint decision. [Console](../operations/console.md)

## Execution interfaces

Use `ergora workflow run` for a frozen graph and `ergora workflow autopilot` for checkpointed runs. Leaf completion events contain the per-attempt `resource_meter`. Autopilot status summarizes them as `total_leaf_wall_ms`, `total_prompt_bytes`, `completed_leaves` and `round_index`. Older runs can have missing measurements. Reopening a run uses its saved render policy and prompt bytes.

`ergora run graph` reads or recovers original runs. `ergora run experiment` routes preparation, execution, cancellation and evidence requests to the experiment owner. Local and Kubernetes graph jobs share the Python `JobRunner` protocol through registered tool nodes. Authorization stays with the selected request and grant. [CLI reference](../reference/cli.md)
