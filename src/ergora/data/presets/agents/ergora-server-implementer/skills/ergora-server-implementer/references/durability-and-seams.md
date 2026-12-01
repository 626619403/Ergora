# Server implementation: durability, short locks, and clean seams

- **Short synchronous locks**: Never hold file locks (`flock`) or mutexes across `await`, RPCs, Temporal updates, subprocesses, or sleeps. Perform synchronous local SQLite (`BEGIN IMMEDIATE`) and atomic command reservation inside the lock, then release before external I/O.
- **Atomic durable writes**: Reuse the repository's canonical atomic-write primitive (sibling temp file -> `0o600` `fchmod` -> flush + `fsync` -> atomic `os.link`/`os.replace` -> `fsync_directory`) instead of raw `write_text`/`write_bytes`/`open('xb')` or copy-pasting helper variants. Read durable files with `O_NOFOLLOW` + `fstat` regular-file verification.
- **No silent catches or unbound variables**: Never swallow broad exceptions (`except Exception: pass`) leaving records stuck in intermediate states. Initialize variables cleanly across every branch so Pyright `standard` reports zero `reportPossiblyUnboundVariable` errors.
- **Deep seams & domain routers**: Keep transport layers thin by grouping routes into domain `APIRouter` modules that call application services. Replace growing `if/elif` chains with protocols and lookup tables.
