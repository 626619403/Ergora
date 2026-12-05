"""Original native dispatch records and exact-run History reconciliation."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from ergora.identity import canonical_sha256


async def find_signal_event(handle, converter, signal_name: str, payload: dict) -> int | None:
    """Stream the original run's history and match the complete signal payload."""
    async for event in handle.fetch_history_events(page_size=100, rpc_timeout=timedelta(seconds=20)):
        if not event.HasField('workflow_execution_signaled_event_attributes'):
            continue
        signal = event.workflow_execution_signaled_event_attributes
        if signal.signal_name != signal_name or len(signal.input.payloads) != 1:
            continue
        values = await converter.decode(signal.input.payloads, [dict])
        if canonical_sha256(values) == canonical_sha256([payload]):
            return event.event_id
    return None


class DispatchRecorded(Exception):
    """Another caller reserved or completed the operation during remote preflight."""

    def __init__(self, status: dict):
        self.status = status


class DispatchJournal:
    def __init__(self, lock, write: Callable[[Path, dict], None], load: Callable[[], dict | None], status: Callable[[dict], dict],
                 check_scope: Callable[[dict], None] | None = None):
        self.lock = lock
        self.write = write
        self.load = load
        self.status = status
        self.check_scope = check_scope

    @contextmanager
    def locked(self, intent: dict) -> Iterator[dict]:
        with self.lock():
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

    def require_run(self, operation: dict) -> None:
        start = self.load()
        if (start is None or canonical_sha256(start) != operation['submission_sha256']
                or self.status(start).get('run_id') != operation['run_id']):
            raise ValueError('Operation no longer matches the original submitted training Run')

    async def reconcile_signal(self, intent, lookup, signal_name, signal, path, receipt, instruction):
        try:
            with self.prefer_receipt(intent):
                handle, _, converter = await lookup()
                event_id = await find_signal_event(handle, converter, signal_name, signal)
        except DispatchRecorded as peer:
            return peer.status
        if event_id is not None:
            return self.signal_receipt(intent, path, receipt(intent, 'history', event_id))
        with self.locked(intent) as current:
            if current['result_saved']:
                return current
        return {**current, 'reconciliation': 'signal_not_found', 'instruction': instruction}
