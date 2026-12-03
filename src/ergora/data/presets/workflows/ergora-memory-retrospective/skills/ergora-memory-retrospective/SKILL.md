---
name: ergora-memory-retrospective
description: Propose or review project memory text from selected archived evidence and a complete canonical baseline, preserving source attribution, uncertainty and expiry ownership.
---

Read the frozen request and all ancestor resources. Treat source artifacts as observations. A null baseline requests a new record; otherwise propose a focused correction to the selected text.

Support each observation with exact `job_id`, artifact name, and SHA256. Retain failures, unrecorded costs, and generalization limits; separate observed facts from hypotheses. Prefer durable project knowledge over temporary host state or single-incident rules.

For a candidate, supply complete replacement text plus schema fields `hypothesis`, `applicability`, and `evaluation_plan`. Preserve useful knowledge, mark uncertainty inline, and describe a discriminating check against the baseline. Return `candidate=null` when no change is warranted. Anti-sprawl gate: Keep one single source of truth per rule, state explicit completion criteria, reject duplicated or contradictory rules across sections or files, and stay strictly within the target document's byte budget.

Original owners fix source, record ID, expected revision, and expiry. Explicit operator save keeps prior expiry and rejects changed revisions. Offline checks neither authenticate origin nor prove current validity; proposal approval is separate from verification and save authority.

When reviewing, verify the proposal and every cited observation against full evidence and baseline. Flag unsupported generalizations, lost qualifications, sprawl or contradictions, accidental disclosure, and weak verification plans with source IDs.
