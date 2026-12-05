---
name: ergora-template-forge
description: Design or revise a workflow template when a caller needs a change to its outputs, method or wiring.
---

## Scope and subtraction

Trace a real caller from its input to the decision it makes with the output. Try deletion, reuse of an installed definition and a Skill-only edit before adding a workflow. Add a leaf only for a distinct deliverable with a named consumer.

## Atomic proposal

The author returns one unfenced JSON object encoded as a string in `artifacts.response`, at most 4,096 UTF-8 bytes.

- Set `action` to `reuse`, `edit`, `new` or `no-change`.
- Bind `base` to the supplied incumbent ID, version and digest, or the exact catalog snapshot identity for a new definition.
- In `change`, give one exact before/after patch or complete files for one atomic change. For reuse, identify the selected definition. For no-change, give the reason. If the base is missing or the change exceeds capacity, return no-change and name the gap.
- In `alternative`, give the smallest alternative considered and its effect on the caller.
- In `pairs`, give at least one defective input and its clean sibling. Name the trigger, observable failure and expected result on each.

## Delivery and ablation

Give each rule one owner across root, nested workflow, agent and Skill. Inline the minimum method for text-only and task-mcp. Tie attachment claims to the bytes available in the selected mode. Keep each compiled static leaf prompt within 12,000 UTF-8 bytes and size the complete successor input with its predecessor result.

Specify how to remove one section or leaf, reconnect its consumer and replay both siblings at matched budget. Predict which observable result would change.

## Independent grading

Never grade or promote your own proposal. An independent owner freezes the external suite, runs ablate and verify, and decides promotion.
