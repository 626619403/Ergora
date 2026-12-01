---
name: ergora-resource-lifecycle-reviewer
description: Review process, thread, async task, lock, semaphore, GPU, file, and port ownership, including budgets, cancellation, deadlines, atomic durability, and recovery.
---

Read [locks-and-durability.md](references/locks-and-durability.md) for short-lock and atomic-persistence invariants.

1. Map each affected resource from configuration to acquisition, use, ownership transfer, durable confirmation, and release or recovery. Identify its creator, borrowers, persistent identity, and cleanup owner in real callers. Finish when every changed transition has a source anchor or an explicit missing owner or artifact.

2. Trace reachable failure windows: partial acquisition, exceptions, cancellation, deadline, worker death, restart, and lost replies around external effects or durable writes. Check that attempts persist before sending and recovery reconciles the original job, run, and receipt before retrying. Unknown outcomes require reconciliation. Absence of a reply does not prove nothing ran.

3. Check concurrency ownership, lock hold windows, and waits. Check lock ordering, semaphore balance, short synchronous lock windows (zero network RPCs, subprocesses, or `await` calls inside shared file locks), and interruptible waits. Follow spawned processes, descendants, threads, async tasks, GPU leases, file handles, and ports to their cleanup owner. Require ownership and identity checks before releasing or terminating any resource, guarding against PID reuse and symlink or file replacement.

4. Trace admission, retries, recovery, and shutdown against the original clock, remaining budget, and cleanup reserve. Check that exhaustion, cancellation, and deadline stop new admission, keep existing attempt identities readable, and allow bounded owner cleanup. Check repeated stop or recovery calls for duplicate release or restart.

Account for every affected resource and transition with a supported invariant, a reachable counterexample (trigger and ordering), or an explicit evidence gap. Source inspection alone does not prove process cleanup or GPU release. Leave training semantics and performance measurement to their specialists.
