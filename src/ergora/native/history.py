"""Original native dispatch records and exact-run History reconciliation."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from ergora.storage.assets import canonical_sha256, fsync_directory
from ergora.storage.state import file_lock


async def find_signal_event(handle, converter, signal_name: str, payload: dict) -> int | None:
    """Stream the original run's history and match the complete signal payload."""
    from dev_platform.contracts import canonical_sha  # pyright: ignore[reportMissingImports]

    async for event in handle.fetch_history_events(page_size=100, rpc_timeout=timedelta(seconds=20)):
        if not event.HasField('workflow_execution_signaled_event_attributes'):
            continue
        signal = event.workflow_execution_signaled_event_attributes
        if signal.signal_name != signal_name or len(signal.input.payloads) != 1:
            continue
        values = await converter.decode(signal.input.payloads, [dict])
        if canonical_sha(values) == canonical_sha([payload]):
            return event.event_id
    return None


class DispatchRecorded(Exception):
    """Another caller reserved or completed the operation during remote preflight."""

    def __init__(self, status: dict):
        self.status = status


class DispatchJournal:
    def __init__(self, lock: Path, load: Callable[[], dict | None], status: Callable[[dict], dict],
                 check_scope: Callable[[dict], None] | None = None):
        self.lock = lock
        self.load = load
        self.status = status
        self.check_scope = check_scope

    @contextmanager
    def locked(self, intent: dict) -> Iterator[dict]:
        with file_lock(self.lock):
            if self.check_scope is not None:
                self.check_scope(intent)
            if canonical_sha256(self.load()) != canonical_sha256(intent):
                raise ValueError('Dispatch no longer matches its original saved intent')
            yield self.status(intent)

    @contextmanager
    def prefer_receipt(self, intent: dict) -> Iterator[None]:
        """An unavailable read or stale preflight can yield a peer's verified receipt."""
        from temporalio.service import RPCError  # pyright: ignore[reportMissingImports]

        try:
            yield
        except (OSError, ValueError, RuntimeError, RPCError):
            with self.locked(intent) as current:
                if current.get('result_saved'):
                    raise DispatchRecorded(current) from None
            raise

    @staticmethod
    def write(path: Path, record: dict) -> None:
        from agent_platform.core import write

        write(path, record)
        fsync_directory(path.parent)

    @staticmethod
    def require_prepared(current: dict) -> None:
        if current['status'] != 'prepared':
            raise DispatchRecorded(current)

    def start_rejection(self, intent: dict, path: Path, record: dict) -> None:
        with self.locked(intent) as current:
            if record['reason'] == 'start_conflict':
                if current['status'] != 'unknown':
                    raise ValueError('Start conflict differs from its original dispatch checkpoint')
            else:
                self.require_prepared(current)
            self.write(path, record)

    def start_receipt(self, intent: dict, path: Path, receipt: dict, *,
                      before_commit: Callable[[], None] | None = None) -> dict:
        with self.locked(intent) as current:
            if current['status'] == 'submitted' and current['run_id'] == receipt['run_id']:
                return current
            if current['status'] != 'unknown':
                raise ValueError('Start receipt differs from its original dispatch checkpoint or Run')
            if before_commit is not None:
                before_commit()
            self.write(path, receipt)
            return self.status(intent)

    def signal_receipt(self, intent: dict, path: Path, receipt: dict) -> dict:
        with self.locked(intent) as current:
            if receipt['delivery'] == 'not_sent':
                if current['status'] != 'prepared':
                    return current
            elif current['status'] == 'requested':
                # Both the acknowledgment and matching History prove this exact signal.
                return current
            elif current['status'] != 'unknown':
                raise ValueError('Signal receipt requires its original dispatch checkpoint')
            self.write(path, receipt)
            return self.status(intent)
