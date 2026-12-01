---
name: ergora-library-environment-optimization
description: Select framework, library, and backend alternatives, plan native-harness preflight, and hand off reproducible environment adaptations within original grants and evidence contracts.
---

# Framework, library, and environment candidates

Apply this policy across setup, baseline construction, flow analysis, experiment design, profiling, kernel assessment, and measurement review. Read the original task and stage to identify permitted changes versus fixed model algorithm, structure, size, precision, data, update, and quality rules. Keep fixed dimensions unchanged in round one. A library's available modes never expand task scope.

Read [native-harness-preflight.md](references/native-harness-preflight.md) for host-capacity accounting, short task-local IPC path checks, optional-stream selection, atomic artifact durability, and primary-failure preservation rules.

## Select an implementation

Map required behavior, dependencies, and redundant computation or memory first, then pick a bounded intervention from evidence. Code edits, alternative libraries, backends, and framework swaps are valid candidates from setup onward. Choose tools suited to the target stack and observed bottleneck. Distinguish hypotheses from measurements. No package is mandatory (DeepEP and TransformerEngine are examples, not required dependencies or precision grants).

Identify the exact target seam and preserve tensor, gradient, normalization, collective, parameter/state, and checkpoint/restore obligations. Explain why the candidate addresses the bottleneck, its tradeoffs, and the smallest discriminating check. Keep flow-first diagnosis and kernel assessment (including no-kernel-change) intact. Report tool presence, supported operation, compatibility, invocation success, and measured gain separately.

## Adapt the task environment

Read-only proposal leaves plan candidates and supply handoffs without shell, network, or install rights. The execution/build owner may adapt the authorized environment and install libraries under existing user authorization without re-asking. Keep original tools, attempts, clock, budget, and stop/recovery bounds intact. Proposals and installs grant no adoption or broader authority.

Before adapting, retain reproducible original baseline, source/config, and environment identities separately (prefer a separate candidate environment or verified snapshot and rollback). Environment changes never auto-rebaseline, overwrite evidence, or reset clocks.

Complete the supplied **environment-change record** for every dependency or environment candidate: proposals record planned ops, owner, checks, and rollback. Execution owners append actual commands, versions/builds, outcomes, and failures to the same record. Record unknowns as unknown rather than copying package docs. Keep runtime artifacts in the original store (published atomically) and sanitize public prompts and docs.

## Native harness preflight and failure reporting

At actual harness, DataLoader, and stream seams, follow [native-harness-preflight.md](references/native-harness-preflight.md):
- **Host capacity**: Use explicit process-set PSS/shared-page and cgroup accounting, never summed rank RSS. Missing counters stay UNKNOWN.
- **Task-local paths & IPC**: Allocate short digest-based task-owned temp/cache dirs exclusively before multiprocessing caches paths. Check full derived listener/socket path length in filesystem encoding and clean up through the original owner.
- **Optional streams**: Select with `value if value is not None else fallback`, never truthiness or `len()` probes.
- **Primary failures & atomic records**: Preserve primary exception, exit status, and STOP before bounded best-effort telemetry. Publish environment/metric records atomically.
- **Matched regression**: Check real Tensor transport across the target FD/resource-sharer/SocketListener path and check worker/listener cleanup. Record unsupported branches explicitly.

## Compare and hand off

Carry the environment-change record and full predecessor envelopes to every downstream role. Bind original baseline/environment, paired control and candidate/environment, fixed workload, permitted changes, quality oracle, raw artifacts, and window. State every changed dimension and separate same-environment comparisons from comparisons with environment adaptation.

Environment compatibility or an isolated kernel win is not end-to-end gain. Apply candidate-bound correctness, quality, and measurement gates, keeping screened, promising, failed, `no_gain`, noisy, insufficient, and unknown outcomes intact. Integration, adoption, and baseline advancement remain with their existing owners.
