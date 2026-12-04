# CLI, HTTP and console transport

English · [简体中文](../zh-CN/architecture/interfaces.md) · [Documentation](../README.md)

## Graphical pages and low code

The frontend uses first-party native ES modules with bundled Cytoscape, without Node builds or runtime CDN, defaulting to the **Obsidian Dark Studio** theme (`data-theme="obsidian"` with an optional light-contrast toggle persisted in `localStorage`). `app.js` owns navigation, refresh and graph mount/dispose; `studio.js` owns the 48px Activity Rail, `Cmd/Ctrl+K` Command Palette, non-blocking slide-over inspection/goal drawer, safe text-only character micro-animation corner widget (consuming optional read-only `/api/ui/animations*` endpoints with a pure-Unicode Convergent Prism fallback and `prefers-reduced-motion: reduce` support), and read-only Supervisor Goal Mode HUD; `api / ui / state` provide transport, DOM and UI selection, without storing formal execution truth.

```mermaid
flowchart TB
  App[app.js] --> Studio[studio.js / rail, palette, drawer, char widget, goal HUD]
  App --> Views[overview / tools / memory / skills / research / projects]
  App --> Draft[workflow.js / work-unit drafts]
  App --> Definitions[definitions.js / definition library and revision sessions]
  App --> Tasks[tasks.js / Development Task details and original-ID recovery]
  App --> Training[training.js / explicit original-experiment control]
  Training --> TrainingPanels[training-preparation / training-cancellation / training-evidence]
  App --> Retrospectives[retrospectives.js / complete evidence and candidate export]
  Retrospectives --> Shared
  App --> Issues[issues.js / current issues and offline snapshots]
  Views --> Agents[agents.js / independent invocations]
  Views --> RoleMatrix[role-matrix.js / role backend and model routing matrix]
  Definitions --> Graph[composition-graph.js / published preview graph]
  Definitions --> Compare[composition-comparison.js / two exact previews]
  Tasks --> Selection[task-composition.js / manifest and per-leaf selection]
  Tasks --> Candidate[candidate-observation.js / explicit original-candidate branch observation]
  Candidate --> Shared
  Tasks --> SavedReview[candidate-review.js / existing-review links and offline reads]
  Tasks --> WritebackView[issue-writeback.js / original-intent prepare, send, status and bounded observation]
  WritebackView --> WritebackOwner[issue_writebacks / existing common lifecycle]
  SavedReview --> Shared
  Selection --> Fields[binding-fields.js]
  Views --> Fields
  App --> Shared[api / ui / state]
```

- **Work-unit drafts**: `workflow.js` owns semantics, complete JSON / raw unit text, target IDs / observed revisions, bounded commands / undo-redo and layout. Buffers are isolated by control directory / project; saving still calls drafts/reference and does not directly become a Development Task.
- **Independent definition revision**: `definitions.js` calls the two original use-case types; JSON/YAML are only input syntaxes for the same structure. Complete resource changes derive from a new staging tree; preview returns candidate digest and directories, and check/publish rechecks the accepted candidate. CLI/HTTP do not implement separate file-identity algorithms.
- **Published graphs and comparison**: `composition-graph.js` displays original-compiler complete paths, structural / control / data relationships and full-text inspector, supporting collapse / search / keyboard selection; graph positions do not enter digests. Comparison only projects two published previews under the same grant, without inferring permissions or compiling unpublished candidates in the browser.
- **Development Task selection**: `tasks.js` follows original creation / original-ID recovery use cases, collects optional source snapshots and submits existing definition3 when a complete execution composition exists; `task-composition.js` holds only complete manifest selection, unit allocation and per-leaf bindings; `binding-fields.js` handles shared schema-field display. Formal admission remains in the backend. Original v7 exported records can open the cohesive observation dialog in `candidate-observation.js`, calling existing `issues.application.remote_candidate`; the task owner supplies fixed original records and liveness conditions independent of old modal contents. Observation owner manages only temporary base selection, asynchronous generations and safe result display, without persistence or provider dispatch. `candidate-review.js` encapsulates explicit saving / original-field recovery and independent SHA reads for existing PRs/MRs, reusing original `issues.application.link_review / review_link`; recovery through the same idempotent POST may save for the first time, so the page does not claim read-only status or create a browser recovery ledger. `issue-writeback.js` encapsulates comment / label preparation and original-field recovery, independent SHA status, explicit sending and bounded observation, directly consuming original `issue_writebacks` common lifecycle; the page manages only temporary selection / busy state, without provider dispatch or a second ledger, and unknown offers no send entry.

- The Web Console reads Autopilot runs and submits checkpoint decisions through `/api/autopilot/*`. `POST /api/autopilot/runs` forwards `owner_receipts` to enable owner receipts at launch. `POST /api/autopilot/runs/{run_id}/decide` forwards `carryover_blockers` to select advisory blockers for the next revision. The corresponding CLI flags are `--owner-receipts` and `--carryover-blocker`. [Autopilot guide](../operations/autopilot.md)
- **Obsidian Studio shell and Goal Mode HUD**: `studio.js` binds the Activity Rail zones, `Cmd/Ctrl+K` palette, theme switcher, slide-over drawer, and optional `/api/ui/*` metadata without introducing inline event handlers or `innerHTML` sinks. Its Supervisor Goal Mode HUD probes `/api/goals` strictly within the active `(project, control_home, selection_generation)` scope and degrades honestly to a read-only contract explanation when backend Goal Mode routes are not mounted; browser state never creates a second scheduler or synthetic goal lock.
- **Role backend and model routing matrix**: `role-matrix.js` mounts in `tools.js` and opens from the `Cmd/Ctrl+K` palette. It calls `GET /api/projects/{project_id}/role-bindings`, `POST /api/projects/{project_id}/role-bindings/preview`, and `PUT /api/projects/{project_id}/role-bindings`. `binding-fields.js` adds `model_catalog` datalist suggestions. Operators filter by template, pick presets such as `hybrid-gemini-codex`, or edit per-role backends, custom model IDs, and effort fields. Tool parameters stay isolated between `reasoning_effort` and `effort`. Every console batch write sends `preview_sha256` with the expected project revision. Any draft edit clears the cached preview immediately. The panel degrades cleanly on HTTP 404 and never switches models silently.

View / home / project / original run / edit generation constrain late replies; replaced sessions cannot save into new sessions. Draft and resource buffers use bounded in-memory history / sessionStorage, with explicit download / clear options on corruption or quota failure. Layouts, collapse state and browser caches are not contracts, execution ledgers or collaborative-editing stores.

Current low code can adjust supported tools / models, budgets, resources, expert compositions, constrained DAGs and per-instance backends. New trusted stages, arbitrary-role scheduling, runners or communication protocols still require code and versioned acceptance; drawing an edge does not implement them automatically.
