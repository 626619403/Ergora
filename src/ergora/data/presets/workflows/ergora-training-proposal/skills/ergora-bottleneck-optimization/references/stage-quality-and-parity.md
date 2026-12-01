# Stage-selected optimization quality, parity, and graduation checklist

Apply checks strictly matched to the current optimization stage and goal. Never block early profiling on code-style polish, and never graduate winning code with dead branches or unverified parity.

## 1. Contract-parity replay ladder (candidate & kernel stages)
Progress up the smallest faithful rung before spending target-scale GPUs, stating explicitly which rungs ran and which remain unverified:
1. **Config & serialization parity**: Effective config, parameter counts, tensor layouts, and checkpoint schemas match declared bounds.
2. **Deterministic single-step replay**: Use a frozen microbatch, seed, and RNG state to check forward logits, loss, and backward gradients within tolerance. Keep precision and objective fixed unless authorized.
3. **Multi-step update parity**: Multiple optimizer + grad-clip steps match baseline update trajectory without silent drift or NaN/Inf.
4. **Checkpoint save/restore parity**: Strict resume reproduces post-resume forward/backward/optimizer states identically.
5. **Target-scale paired throughput & memory**: Paired end-to-end runs on identical hardware, topology, and measurement window check sustained gain beyond the noise floor.

## 2. Artifact durability and lock discipline (experiment & harness stages)
- Publish experiment metrics, comparison ledgers, and checkpoint markers atomically (temp file -> `fsync` -> `os.replace`/`os.link` -> parent dir `fsync`) so crashed runs never leave half-written JSON misread as a valid baseline.
- Keep shared GPU-pool and ledger locks short and synchronous. Never hold a file lock across remote scheduler calls, training launches, or sleeps.
- Keep primary failure exceptions and STOP/cancellation state intact. Keep telemetry bounded and best-effort.

## 3. Two-axis measurement review & zero-legacy graduation (integration stage)
- **Two-axis review**: Report *Proposal/Method Fidelity* separately from *Observed Measurement/Quality Evidence* so a clean proposal never masks missing runs or inconclusive variance.
- **Zero-legacy graduation**: When a winning optimization graduates to main code, delete defeated branches, dead feature flags, and unused toggles. Ship only the accepted implementation and explicitly approved user knobs.
- **Deterministic gates on touched code**: Run configured repo lint, type-check, and boundary tests on graduated code. Prune temporary exploration tests that only mirror discarded prototypes.
- **Unambiguous Chinese reporting**: For Chinese optimization reports, draft conclusions, metrics, and risks in clear short English first. Check for unambiguous terms and no synonym drift, then render direct natural Chinese.
