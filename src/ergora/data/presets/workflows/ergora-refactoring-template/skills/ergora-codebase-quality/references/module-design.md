# Deep modules, seams, and ownership

Use precise design terms across inventory, plan, implementation, and review:

- **Module**: A unit of code behind an interface (package, file, class, or function) that owns one responsibility.
- **Interface**: Everything a caller must know to use a module: types, invariants, ordering, error modes, configuration, and performance limits. It covers more than the call signature.
- **Depth (leverage)**: The ratio of hidden internal complexity to interface surface. Deep modules hide real work behind a narrow interface. Shallow modules expose almost as much complexity as they contain.
- **Seam**: A boundary where one implementation can swap for another without changing callers.
- **Adapter**: One concrete implementation behind a seam.
- **Locality**: Keeping code that changes together in the same module.

## Design It Twice and seam rules

Before committing to a refactor plan, compare two or three distinct interface shapes by depth, locality, and seam placement. Pick the smallest interface that hides real complexity from actual callers.

Apply the two-adapter rule: one adapter behind a seam is a hypothetical seam, and two real adapters establish a genuine seam. Separate external seams (databases, network services, OS processes, external tools) from internal seams (where domain policies vary). Keep single-use orchestration with its current owner. Historical immutable bundles represent past versions, not evidence that runtime code needs another abstraction layer.

Classify every dependency by how callers exercise it: local computation, a local substitutable dependency, an owned remote system, or an external service. Use an existing library or project owner when adequate. For an adapter, include construction, configuration, execution, and resource lifetime in one contract. Select implementations at the existing factory or lookup table instead of scattering `if/elif` switches.

When a single-variant module expands polymorphically (`1 -> 2 -> N`) or a growing domain splits, co-evolve file/directory topology proportionally instead of freezing the file tree (for example, promote a large `foo.py` into `foo/{base,registry,<member_a>,<member_b>,__init__}.py` so peers sit side-by-side depending one-way on `base` with zero member-A leakage into `base`, never burying `BaseX` in member A's file; keep tiny helpers local). Give each peer a narrow, typed, fail-fast `__init__` contract (no unbounded `**kwargs`, giant root config trees, or hidden heavy I/O — parse config in `classmethod from_config(...)` or a builder) and one explicit fail-closed registry/factory (`REGISTRY: dict[str, type[BaseX]]` + `register_*`/`build_*(kind, ...)` or coordinated Factory class rejecting unknown/duplicate kinds without silent legacy fallback or dynamic scanning/metaclass magic). Sequence the migration in two steps: Step 1 = behavior-preserving topology + base/factory + member A green; Step 2 = add member B + shared parameterized contract tests.

## Testability, write ownership, locks, and durability

Design modules to be testable without hacks: pass external dependencies as parameters instead of creating them in `__init__`. Return structured results instead of mutating hidden global state.

Enforce single-owner authoritative write entrypoints. All mutations of durable workflow state, external trackers, registrations, or execution ledgers must pass through one gateway that owns authorization, locking, and attempt-before-send persistence.

Keep shared locks short and synchronous. Never hold a file lock or mutex across network RPCs, subprocess execution, model calls, or sleeps. Persist durable state files atomically: write a sibling temp file, apply restrictive permissions (`0o600`), flush and `fsync` the file, publish with atomic `os.replace` or `os.link`, and `fsync` the parent directory. Read durable files safely with `O_NOFOLLOW` and `fstat` regular-file checks.

## Deletion test and zero-legacy discipline

Run the deletion thought experiment: ask which caller obligations would reappear if an abstraction disappeared. If none would, simplify locally. Keep checks whose owners guard external inputs, persisted identity, concurrency, or cleanup. When migrating active preproduction code, migrate real callers and delete obsolete compatibility shims, version dispatch, and legacy-only tests while keeping immutable persisted data readable.
