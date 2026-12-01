# Native harness preflight, IPC, durability, and failure reporting

Apply these checks at the target's actual harness, DataLoader, and stream seams under the execution owner's grants. Record exact source/candidate, Python and framework builds, OS/container, multiprocessing start method, node/rank/worker layout, tensor-sharing strategy, and cache/temp config. Separate package metadata, standalone controls, and matched target-harness regressions.

## 1. Host capacity accounting
- Use an explicit process-set capacity ledger, never summed rank RSS as physical host usage or admission proof (fork-shared pages count in multiple ranks' RSS).
- Record proportional/shared-page accounting and process coverage separately from host/cgroup availability and anonymous vs file-backed/cache memory, with units, sampling windows, and reader identities.
- Missing or inaccessible counters remain `UNKNOWN` with their availability/error. Never substitute zero.

## 2. Short task-local paths and IPC limits
- Allocate short, task-owned cache/temp namespaces from collision-resistant digests of task/attempt/node/rank identity. Keep full provenance in the record instead of expanding long run names into paths.
- Create directories exclusively and handle occupied paths without reusing an unknown owner's directory.
- Bind per-task/rank environment variables before multiprocessing or `tempfile` consumers cache paths. Preserve global `HOME`/temp settings.
- Check the full derived listener/socket pathname in target filesystem encoding (including runtime-added suffixes and terminator rules) against the real platform limit. A short `TMPDIR` alone is insufficient.
- Keep owned directories alive until the original owner checks worker/listener cleanup, then delete only that scope.

## 3. Optional streams and replay
- Select optional replay or stream objects with `value if value is not None else fallback`.
- Preserve valid empty, non-sized, and infinite iterables. Avoid truthiness, `or`, `len()`, or `__length_hint__` probes unless explicitly required by the object's contract.
- Real iteration retains original finite step/stop budgets and data contracts.

## 4. Primary failures and atomic artifact durability
- Preserve original exception, traceback, exit outcome, and cancellation/STOP identity before secondary diagnostics.
- Keep telemetry best-effort and time/output bounded under remaining budget with its own errors recorded separately. Never hide primary failures, bypass cleanup, swallow STOP, or mark unknown cleanup as success.
- Publish environment-change records, benchmark ledgers, and checkpoint markers atomically (`mkstemp` -> `fsync` -> `os.replace`/`os.link` -> parent `fsync`) so crashed runs never leave half-written JSON misread as valid baselines.

## 5. Target-harness Tensor transport regression
- A pathname-length check alone never certifies Tensor transport.
- Run a matched regression through the target harness/DataLoader with matched build, start method, rank/worker layout, and sharing strategy. Transfer real Tensor batches across the FD/SocketListener path, inspect the socket address, and check cleanup, optional streams, and primary failures.
- Record unsupported/unavailable branches explicitly. Append actual settings, results, and raw artifact identities to `environment-change-record.md`.
