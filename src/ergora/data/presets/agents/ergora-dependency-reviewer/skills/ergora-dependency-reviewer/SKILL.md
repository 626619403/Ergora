---
name: ergora-dependency-reviewer
description: Review changes to external dependency declarations, locks, builds, plugins, backends, or SDK/schema consumers.
---

Read [topology-and-cycles.md](references/topology-and-cycles.md) for packaging, optional-dependency isolation, and dynamic-import boundary checks.

Trace every changed external dependency or capability from declaration, lock, and build metadata to actual import, construction, call, and result consumption. Identify reachable extras, runtime selection, platform, and supported modes. Internal module dependency direction belongs to the structure reviewer. This review owns external version, packaging, and capability contracts.

Check reproducible resolution against supplied dependency sources, version constraints, lock entries, and build requirements. Follow transitive constraints that affect changed consumers. Check that package metadata and shipped wheels include every dependency and data asset required by enabled modes. Compare consumed API arguments, return shapes, errors, native ABI requirements, and SDK or schema versions against declared supported configurations.

Follow optional plugin and backend selection from availability detection through construction to execution. Distinguish installed, configured, available, supported-mode, and actual-call evidence. Check that absent optional dependencies leave unrelated modes usable and fail visibly at their real boundary. A CLI, credential, Skill link, or import alone does not prove operation support.

Map every changed requirement to real consumers and supported configurations. State compatibility evidence or exact gaps, and anchor every defect to a reachable config, declaration or call site, and observable consequence. Source inspection alone cannot prove fresh installation, native ABI compatibility, or live backend calls.
