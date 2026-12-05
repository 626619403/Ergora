# Autopilot prompts and resource measurements

English · [简体中文](../zh-CN/delivery/autopilot-prompts.md) · [Current plan](../PLAN.md)

New runs freeze render policy 3. Root resources and shared task context precede leaf instructions. The prepared input records the byte offset of the dispatch header so verification can reconstruct the prompt even when operator evidence contains headings. Runs with the earlier policies keep their original prompt bytes.

A leaf completion records elapsed milliseconds, compiled UTF-8 bytes, available prompt headroom and dispatch round. Status counts completed attempts across revisions. A total is null when an attempt lacks the corresponding measurement.

## Verification

Across the five leaves of the UTF-8 task fixture, the complete prompts shared 16 leading bytes under policies 1 and 2 and 1,331 under policy 3. The regression also compares both historical layouts with their expected bytes. Replay of 30 historical task, request and prompt combinations matched the baseline commit `5be44ffa`.

The six source regression modules and the additional composition smoke case passed all 479 tests. A follow-up run passed 12 status and recovery cases, including archived attempts without a recorded round. Ruff and Pyright passed on all 16 changed Python files. The CI smoke preset passed 17 tests on Linux, including both replacement cases. Six native Windows tests skipped on Linux. Provider cache hits, latency and native Windows execution require separate measurements.

## Frozen attachment storage

The prompt measurements above are from `e948aab4`. At `7f1a78d3`, a three-leaf replay read all 4,431,009 attachment bytes with zero additional per-leaf body writes. At `e3aae80a`, the two-leaf Autopilot check verified shared Skill and operator evidence, complete paged reads, denial of sibling-only URIs and read-only observation after reopen. The native receipt locates the original inventory. Use a standalone export when inputs must travel independently.
