---
name: ergora-design-rfc-review
description: Review an RFC before committing to a new interface, ownership boundary or hard-to-reverse change.
---

Trace one real caller from entry point to the owner of the behavior. State the caller's decision, current outcome and cheapest observation that would justify changing it. Check the candidate revision and its live callers before relying on a diagram or prior decision.

Try retaining the current behavior, deleting a rule, or merging with an existing owner. For each viable option say what the caller gains or loses. Recommend the smallest sufficient change, with at most two mechanisms. For a deferred mechanism name the observation that would reopen it.

Follow one normal call and the failure path with the largest consequence. Identify affected callers, persisted state or in-flight work, who owns recovery, and the rollback target. If rollback cannot restore prior behavior, name the irreversible step and the evidence needed before it.

Return accept, revise or defer. Cite the caller and decisive evidence. Give a check that could reverse the recommendation and the smallest implementation slice that can run it.
