# Short synchronous locks and atomic durability checklist

## Short synchronous lock discipline
- Never hold a shared file lock (`flock`) or mutex across `await`, network RPCs, Temporal calls, subprocess execution, model calls, or sleeps.
- Restrict shared locks to pure synchronous local state reconciliation (for example SQLite `BEGIN IMMEDIATE` + atomic local command reservation), then release the lock before remote or blocking I/O.
- Check for head-of-line blocking, `BlockingIOError` under concurrent callers, and lock starvation or re-entrancy hazards.

## Atomic file and directory durability
- Durable state files (ledgers, receipts, recovery witnesses, index files, scopes) must never open the live path directly for writing (`write_text`, `write_bytes`, or raw `'xb'`/`'w'`).
- Require the full atomic sequence: sibling temp file (`mkstemp` in target directory) -> restrictive mode (`fchmod` `0o600` before publish) -> write + flush + `os.fsync(fd)` -> atomic `os.link` (exclusive) or `os.replace` -> `fsync_directory(parent)` -> unlink temp in `finally`.
- Durable reads must use `O_NOFOLLOW` + `fstat` `S_ISREG` verification to block symlink and FIFO races.
- SQLite write transactions must use `BEGIN IMMEDIATE` (and WAL where concurrent readers exist) rather than `DEFERRED` read-then-write upgrades.
