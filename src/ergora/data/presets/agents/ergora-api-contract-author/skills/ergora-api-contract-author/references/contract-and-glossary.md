# Contract authoring, strict schemas, and parity fixtures

- **Glossary alignment**: Reconcile every new field, status enum, and API noun with `GLOSSARY.md` before freezing the schema. Reject synonym drift across CLI, HTTP, and workflow boundaries.
- **Strict schema discipline**: Reject unknown fields (`additionalProperties: false` / strict validation). Keep one semantic layer per schema instead of mixing architectures in one flat optional-field bag.
- **Contract-parity fixtures**: Freeze canonical input/expected-output replay fixtures (covering valid acceptance, refusal, conflict, and STOP/revocation edge cases) so direct and managed paths prove identical outcomes.
- **Zero-legacy contracts**: Maintain one current active contract. Remove obsolete version-dispatch fields and legacy-only schemas once callers migrate while keeping immutable historical records readable.
