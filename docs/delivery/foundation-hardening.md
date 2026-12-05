# Foundation hardening

[简体中文](../zh-CN/delivery/foundation-hardening.md) · [Current plan](../PLAN.md)

This record describes the implementations and checks at the revisions cited below. For the current Job and graph interfaces, see the [module map](../architecture/module-map.md).

## Shared document admission

URL readers share lexical validation. Tracker identity preserves the accepted historical API spelling. Definition, Skill and Autopilot YAML readers share a bounded loader and retain their own tag and anchor policies.

The targeted source run passed 273 tests, including repository governance and architecture boundaries. Ruff, source Pyright and the five isolated imports passed.

## Platform admission and storage

GPU pool operations and training search preparation give a Linux admission error. Offline search readback remains portable. The A2A peer publishes a private atomic ready marker, and Autopilot verifies leaf path uniqueness and reports owner storage faults using logical locations.

The targeted source run passed 103 tests and skipped six native Windows tests on Linux. Simulated Windows admission and offline readback passed, along with the repository governance and architecture checks.

## Workflow tool readback

The public CLI lifecycle table covers ForgeKernel and review hotspots. It exercises stop during source preparation and after attempt publication, graph observations before and after the native result is saved, and digest corroboration and mismatch in a fresh process.

The pre-commit run passed 107 tests, including all 12 lifecycle cases, and skipped six native Windows tests on Linux.

The candidate verification report records source and installed-wheel test results with their commit and wheel digest.

## Temporal dispatch

The local operation lock protects intent, attempt and receipt publication. The sender releases it for Temporal calls. Recovery reads the original Run and accepts a matching receipt written by a peer. The training budget permit, native process ownership and prepared Git ref transaction retain their original lifetimes.

The required source suite passed 935 tests with local Temporal enabled. Seventeen focused cases exercised overlapping calls and recovery. Three cases using all 142 baseline measurement digests verified offline readback, STOP and refusal of new work. The original gate source list is byte-identical to the baseline.

Pyright reported zero errors across all 13 changed production files. The repository Pyright gate, Ruff and diff checks passed. The verified Git source tree is `6bb04830dfe2de2837646f057b240c740c04fe9f` and the test tree is `f467e959ccedf7c2456cc1b428463e8c9428e01f`.

The direct development and training operation suites passed 278 tests. Two additional training-submission runs each exercised 266 cases. The disk-backed run missed two native process timing checks and the tmpfs run missed a different one. All three cases passed on rerun with their original deadlines.

## Receipt and wheel verification

The CI runner verifies that pytest resolves `ergora` from a non-editable site-packages installation whose `RECORD` entries and installed file digests match the selected candidate wheel before recording candidate-bound qualification output. Autopilot enforces original Agent policy and project revision provenance on current-format runs at final acceptance and handoff, verifies completed leaf receipts before releasing or approving after-leaf checkpoints, and rejects ambiguous legacy revision replays lacking recorded carryover blocker selections.

Invalid tagged YAML booleans raise a validation error and map to HTTP 400 rather than HTTP 500, and both English and Simplified Chinese interface guides document the HTTP `owner_receipts` and `carryover_blockers` fields.
