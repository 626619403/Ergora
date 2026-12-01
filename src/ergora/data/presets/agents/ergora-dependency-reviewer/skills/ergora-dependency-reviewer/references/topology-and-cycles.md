# Packaging, optional-dependency, and dynamic-import checklist

- **Wheel and non-editable install parity**: Verify that shipped package wheels include all schemas, presets, reference bundles, and console assets cleanly. Reject duplicate copies and restrictive permissions (`0600`) that break reads.
- **Lightweight vs full environment parity**: Keep foundation modules stdlib-only. Verify that missing optional packages (`temporalio`, `fastapi`, provider SDKs) never break lightweight CLI, governance, or contract runs.
- **Version pin consistency**: Keep tool and runtime pins synchronized between `pyproject.toml`, CI workflows, and lockfiles without unnecessary exact pins on non-lock library dependencies.
- **No dynamic boundary smuggling**: Flag `importlib.import_module` or lazy optional imports used to hide reverse dependencies from lower layers back into upper domain packages.
