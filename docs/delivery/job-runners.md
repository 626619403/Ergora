# Job runners and reusable evidence

English · [简体中文](../zh-CN/delivery/job-runners.md) · [Current plan](../PLAN.md)

This record describes the implementations and checks at the revisions cited below. For the current Job and graph interfaces, see the [module map](../architecture/module-map.md).

The local runner uses the existing process supervisor and original GPU guard. Its terminal receipt records the exit status. Kubernetes submissions use the batch Job UID and collect individual Pod logs and metadata.

Callers import `JobSpec` from `ergora.runtime.jobs.contract` and `get_job_runner` from `ergora.runtime.jobs.registry`. Keep the returned handle for observation, cancellation and artifact reads. Local run and job IDs reserve one submission in the selected directory. Kubernetes requires a container image, a working kubectl context and access to Jobs, Pods and Pod logs. Background cancellation reports the original Pods as draining until their disappearance is observed.

The experiment readers verify selected MLflow metrics and artifacts, CPU profile captures, baseline comparisons, archive references and screen evidence. The shared task acceptance code retains STOP fences, successor identities, waits and release decisions. Replaying six frozen cases produced 21 byte-identical results against the parent revision, including seven STOP projections.

Across the requested source suites, 1,646 distinct cases passed after reruns and ten skipped because the optional local Temporal CLI was unavailable. The 40 runner cases exercised real local process trees, the GPU guard and pool with simulated inventory, and a stubbed kubectl. Live cluster execution and a physical GPU workload remain unverified.

Thirty-one training cases failed during the parallel run. Twenty-eight passed on the serial rerun. The other three passed together with their original deadlines and assertions on both the parent revision and this implementation. Ruff and Pyright passed across all changed Python files. The runtime package has zero outgoing package dependencies.
