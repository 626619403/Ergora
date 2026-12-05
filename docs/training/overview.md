# Prepare and measure a training experiment

English · [简体中文](../zh-CN/training/overview.md) · [Documentation](../README.md)

## Preparation

Install `training-optimization-specialists` for a read-only proposal, or `training-flow-map` to map a workload first. Register the project and its experiment installation. Preview and confirm the baseline, trusted runner and experiment specification. Freeze code, dataset, parallel layout, quality thresholds, timing windows and resource limits before measuring. [Experiment preparation](prepare-experiments.md) · [Specialists](specialists.md)

## Paired measurements

The experiment owner compares independent baseline/candidate pairs. Record both execution orders, retained raw measurements and correctness evidence for the same workload. Synthetic CPU observations can check the comparison format. A performance gate can return `ELIGIBLE_FOR_HUMAN_REVIEW`. Adoption requires an explicit decision bound to `evidence_sha256`. [Evidence and approval](evidence-and-approval.md)

## Execute and recover

Submit the exact prepared experiment and confirm execution against its original request. Retain the first attempt, original ID, clock and stop observation after an uncertain response. The bounded selection uses fixed candidates. CPU profile and MLflow readers inspect original artifacts. [Execution and cancellation](execution.md) · [Bounded rounds](controllers.md)
