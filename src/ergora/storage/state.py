"""Durable local state shared by the CLI and control plane."""

import errno
import json
import os
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

_TABLES = {
    "projects": "(id TEXT PRIMARY KEY, document TEXT NOT NULL)",
    "agent_runs": "(id TEXT PRIMARY KEY, project TEXT NOT NULL, document TEXT NOT NULL)",
    "memories": "(project TEXT, id TEXT, revision INTEGER, document TEXT NOT NULL, PRIMARY KEY(project, id, revision))",
    "memory_mirrors": "(project TEXT, endpoint TEXT, id TEXT, revision INTEGER, binding TEXT NOT NULL, PRIMARY KEY(project, endpoint, id))",
    "skill_versions": "(project TEXT, digest TEXT, document TEXT, PRIMARY KEY(project,digest))",
    "skill_heads": "(project TEXT, name TEXT, digest TEXT, revision INTEGER, PRIMARY KEY(project,name))",
    "skill_events": "(project TEXT, name TEXT, document TEXT)",
    "evaluation_suites": "(project TEXT, digest TEXT, document TEXT, PRIMARY KEY(project,digest))",
    "evaluations": "(id TEXT PRIMARY KEY, project TEXT, document TEXT)",
    "optimizations": "(id TEXT PRIMARY KEY, project TEXT, document TEXT)",
    "research_runs": "(id TEXT PRIMARY KEY,project TEXT,cancel INTEGER,document TEXT)",
    "source_snapshots": "(project TEXT,url TEXT,sha TEXT,document TEXT,PRIMARY KEY(project,url,sha))",
    "source_heads": "(project TEXT,url TEXT,sha TEXT,PRIMARY KEY(project,url))",
    "research_proposals": "(id TEXT PRIMARY KEY,project TEXT,document TEXT)",
    "drafts": "(project TEXT,id TEXT,document TEXT,PRIMARY KEY(project,id))",
    "kernel_runs": "(id TEXT PRIMARY KEY, project TEXT, document TEXT)",
}


def _writer_fences(db: sqlite3.Connection, table: str, version: int) -> None:
    for operation in ("INSERT", "UPDATE", "DELETE"):
        db.execute(f'''CREATE TRIGGER "ergora_writer_v{version}_{table}_{operation.lower()}"
            BEFORE {operation} ON "{table}"
            WHEN ergora_writer_schema_version() IS NOT {version}
            BEGIN SELECT RAISE(ABORT, 'Incompatible Ergora writer; upgrade before writing'); END''')


def _schema_v1(db: sqlite3.Connection) -> None:
    with closing(sqlite3.connect(":memory:")) as expected:
        for table, declaration in _TABLES.items():
            expected.execute(f'CREATE TABLE "{table}" {declaration}')
            columns = [tuple(row) for row in db.execute(f'PRAGMA table_xinfo("{table}")')]
            if columns and columns != expected.execute(f'PRAGMA table_xinfo("{table}")').fetchall():
                raise ValueError(f"Unsupported legacy table layout: {table}; original data was not rewritten")
            db.execute(f'CREATE TABLE IF NOT EXISTS "{table}" {declaration}')
            # Old 0.2.0 clients never inspect user_version. Requiring a registered
            # writer function also fences their already-open SQLite connections.
            _writer_fences(db, table, 1)


def _schema_v2(db: sqlite3.Connection) -> None:
    tables = {
        "issue_snapshots": "(project TEXT NOT NULL, sha TEXT NOT NULL, first_observed_at TEXT NOT NULL, document TEXT NOT NULL, PRIMARY KEY(project,sha))",
        "issue_task_links": "(project TEXT NOT NULL, snapshot TEXT NOT NULL, task_id TEXT NOT NULL, creation_sha TEXT NOT NULL, sha TEXT NOT NULL, document TEXT NOT NULL, PRIMARY KEY(project,snapshot,task_id,creation_sha), UNIQUE(project,sha))",
    }
    for table, declaration in tables.items():
        db.execute(f'CREATE TABLE "{table}" {declaration}')
    db.execute('CREATE INDEX issue_task_links_target ON issue_task_links(project,task_id,sha)')
    # Fence connections opened by schema-v1 clients before this migration too.
    for table in _TABLES:
        for operation in ("insert", "update", "delete"):
            db.execute(f'DROP TRIGGER "ergora_writer_v1_{table}_{operation}"')
    for table in (*_TABLES, *tables):
        _writer_fences(db, table, 2)


def _schema_v3(db: sqlite3.Connection) -> None:
    tables = {
        'issue_writebacks': '(project TEXT NOT NULL, sha TEXT NOT NULL, scope TEXT NOT NULL, document TEXT NOT NULL, attempt TEXT, result TEXT, PRIMARY KEY(project,sha), UNIQUE(project,scope))',
        'issue_writeback_observations': '(project TEXT NOT NULL, write_sha TEXT NOT NULL, sha TEXT NOT NULL, document TEXT NOT NULL, PRIMARY KEY(project,write_sha,sha))',
    }
    for table, declaration in tables.items():
        db.execute(f'CREATE TABLE "{table}" {declaration}')
    previous = (*_TABLES, 'issue_snapshots', 'issue_task_links')
    for table in previous:
        for operation in ('insert', 'update', 'delete'):
            db.execute(f'DROP TRIGGER "ergora_writer_v2_{table}_{operation}"')
    for table in (*previous, *tables):
        _writer_fences(db, table, 3)


def _schema_v4(db: sqlite3.Connection) -> None:
    db.execute('''CREATE TABLE candidate_review_links
        (project TEXT NOT NULL, scope TEXT NOT NULL, sha TEXT NOT NULL, document TEXT NOT NULL,
         PRIMARY KEY(project,scope), UNIQUE(project,sha))''')
    previous = (*_TABLES, 'issue_snapshots', 'issue_task_links',
                'issue_writebacks', 'issue_writeback_observations')
    for table in previous:
        for operation in ('insert', 'update', 'delete'):
            db.execute(f'DROP TRIGGER "ergora_writer_v3_{table}_{operation}"')
    for table in (*previous, 'candidate_review_links'):
        _writer_fences(db, table, 4)


def _schema_v5(db: sqlite3.Connection) -> None:
    # Memory expiry changes persisted semantics, without changing table layouts.
    # Previous clients must not overwrite limits they cannot interpret.
    tables = (*_TABLES, 'issue_snapshots', 'issue_task_links',
              'issue_writebacks', 'issue_writeback_observations', 'candidate_review_links')
    for table in tables:
        for operation in ('insert', 'update', 'delete'):
            db.execute(f'DROP TRIGGER "ergora_writer_v4_{table}_{operation}"')
        _writer_fences(db, table, 5)


def _schema_v6(db: sqlite3.Connection) -> None:
    # Frozen design requirements cannot be dropped by older project writers.
    # Registration journals and native files keep their separate versions.
    tables = (*_TABLES, 'issue_snapshots', 'issue_task_links',
              'issue_writebacks', 'issue_writeback_observations', 'candidate_review_links')
    for table in tables:
        for operation in ('insert', 'update', 'delete'):
            db.execute(f'DROP TRIGGER "ergora_writer_v5_{table}_{operation}"')
        _writer_fences(db, table, 6)


_MIGRATIONS = (_schema_v1, _schema_v2, _schema_v3, _schema_v4, _schema_v5, _schema_v6)
SCHEMA_VERSION = len(_MIGRATIONS)


@contextmanager
def file_lock(path: Path, *, blocking: bool = True, timeout: float | None = None):
    """Cross-process mutex; keep the file open for the whole remote operation."""
    if os.name == "nt":
        stream = path.open("a+b")
    else:
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags, 0o600)
        stream = os.fdopen(descriptor, "a+b")
    with stream as lock:
        if os.name == "nt":
            import msvcrt
            # Byte-range locks may extend beyond EOF; never rewrite a locked byte.
            deadline = None if timeout is None else time.monotonic() + timeout
            while True:
                lock.seek(0)
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as error:
                    if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    if not blocking or (deadline is not None and time.monotonic() >= deadline):
                        raise BlockingIOError("File is locked by another operation") from error
                    time.sleep(.05)
            try:
                yield lock
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            if blocking and timeout is not None:
                deadline = time.monotonic() + timeout
                while True:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= deadline:
                            raise
                        time.sleep(.05)
            else:
                fcntl.flock(lock, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            yield lock


def now() -> str:
    return datetime.now(UTC).isoformat()


def resolve_home(root: Path | None = None) -> Path:
    location = root or os.environ.get("ERGORA_HOME")
    if location is None:
        if os.name == "nt":
            variable, user_directory, app_directory = "LOCALAPPDATA", "AppData/Local", "Ergora/data"
        else:
            variable, user_directory, app_directory = "XDG_DATA_HOME", ".local/share", "ergora"
        configured_data = os.environ.get(variable)
        data_root = Path(configured_data) if configured_data is not None else Path.home() / user_directory
        location = data_root / app_directory
    return Path(location).expanduser().resolve()


class State:
    def __init__(self, root: Path | None = None, *, read_only: bool = False, existing_only: bool = False):
        self.root = resolve_home(root)
        self._read_only = read_only
        self._existing_only = read_only or existing_only
        if self._existing_only:
            if not (self.root / "ergora.sqlite3").is_file():
                raise ValueError("No existing Ergora state database in the selected home")
            return
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with file_lock(self.root / ".schema.lock"), closing(self._open()) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == SCHEMA_VERSION:
                return
            if not 0 <= version < SCHEMA_VERSION:
                raise ValueError(f"Unsupported database schema {version}; this Ergora supports {SCHEMA_VERSION}. Use a compatible release")
            backup = None
            try:
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    if db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                        directory = self.root / "backups"
                        directory.mkdir(exist_ok=True, mode=0o700)
                        backup = directory / f"schema-v{version}-{uuid.uuid4().hex}.sqlite3"
                        staging = backup.with_suffix(".sqlite3.part")
                        complete = False
                        try:
                            # A separate reader avoids backup waiting on its own
                            # write transaction; BEGIN IMMEDIATE excludes writers.
                            uri = (self.root / "ergora.sqlite3").as_uri() + "?mode=ro"
                            with closing(sqlite3.connect(uri, uri=True)) as source, closing(sqlite3.connect(staging)) as target:
                                source.backup(target)
                                if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                                    raise ValueError("Pre-migration database backup failed its integrity check")
                            staging.chmod(0o600)
                            staging.replace(backup)
                            if hasattr(os, "O_DIRECTORY"):
                                dir_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0))
                                try:
                                    os.fsync(dir_fd)
                                finally:
                                    os.close(dir_fd)
                            complete = True
                        finally:
                            if not complete:
                                staging.unlink(missing_ok=True)
                    for next_version in range(version + 1, SCHEMA_VERSION + 1):
                        _MIGRATIONS[next_version - 1](db)
                        db.execute(f"PRAGMA user_version={next_version}")
            except (OSError, sqlite3.Error, ValueError) as error:
                detail = f"Pre-migration DB backup: {backup}" if backup and backup.exists() else "No complete pre-migration DB backup was created"
                raise ValueError(f"State migration failed; database transaction rolled back. {detail}. {error}") from error

    def _open(self, *, timeout=15) -> sqlite3.Connection:
        database = self.root / "ergora.sqlite3"
        if self._existing_only:
            mode = "ro" if self._read_only else "rw"
            db = sqlite3.connect(database.as_uri() + "?mode=" + mode, timeout=timeout, uri=True)
        else:
            db = sqlite3.connect(database, timeout=timeout)
        db.row_factory = sqlite3.Row
        if not self._read_only:
            db.create_function("ergora_writer_schema_version", 0, lambda: SCHEMA_VERSION, deterministic=True)
        return db

    @contextmanager
    def connect(self, *, timeout=None):
        db = self._open() if timeout is None else self._open(timeout=timeout)
        try:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version != SCHEMA_VERSION:
                raise ValueError(f"Unsupported database schema {version}; expected {SCHEMA_VERSION}. Reopen with a compatible Ergora release")
            with db:
                yield db
        finally:
            db.close()

    def project(self, project_id: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT document FROM projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise ValueError(f"Unknown project: {project_id}")
        return json.loads(row[0])
