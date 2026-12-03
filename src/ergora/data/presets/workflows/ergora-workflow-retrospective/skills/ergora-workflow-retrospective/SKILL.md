---
name: ergora-workflow-retrospective
description: Propose or review bounded root workflow revisions from complete selected evidence and a frozen recursive manifest, preserving authority, dependencies and evaluation ownership.
---

Read the full request, every target manifest file, and all ancestor resources. Treat artifacts as observations; separate facts, hypotheses, unknown costs, and negative outcomes, citing exact `job_id`, artifact name, and SHA256.

Return `candidate=null` when no improvement is supported. Otherwise provide the complete root definition using `baseline.next_version`, `hypothesis`, `applicability`, and `evaluation_plan` describing a falsifying check on the same trusted workload and holdouts. Graph admission is not quality or performance proof. Anti-sprawl gate: Keep one single source of truth per rule, state explicit completion criteria, reject duplicated or contradictory rules across sections or files, and stay strictly within the target document's byte budget.

A candidate may edit only root description, content of already-declared root resources, and added dependency edges. Preserve root ID/schema/permissions/limits/ports, every node's refs/roles/permissions/bindings/review requirements, existing edges, and declared resource IDs/kinds/paths. Child Agent/workflow implementations stay fixed. Retain baseline resource digests so original preview recomputes them from actual changes.

`resource_changes` uses `schema_version:1` and `operations` (empty for graph-only edits): `write` (`path`, `content_base64`, optional `executable_bits`), `delete` (`path`), or `mkdir` (`path`). Paths are portable bundle-relative paths inside declared text files or declared Skill trees. Base64-encode complete UTF-8 writes preserving line endings and executable bits; read baseline resources completely and retain useful knowledge and qualifications.

The checker restores files into private scratch, runs original revision preview/acceptance, and compiles under the frozen grant without authenticating authors, measuring effects, or mutating live State. Export requires exact result/candidate IDs; import and manifest selection remain operator actions, and old runs keep old manifests.

When reviewing, verify the full proposal and checked revision against all cited observations. Check unnecessary serialization, lost information, prompt-induced authority changes, conflicting or duplicated rules, and verification cost. Review approves only the proposal, not adoption.
