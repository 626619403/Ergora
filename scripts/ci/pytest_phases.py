"""Pytest observations without replacing its multiprocessing-safe entry point."""

import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

import pytest

SMOKE_TESTS = (
    'tests/test_windows.py',
    'tests/test_state_migrations.py::test_abrupt_process_exit_during_init_recovers_the_old_transaction',
    'tests/test_repo_governance.py::test_repository_hygiene_and_external_confidentiality_gate',
    'tests/test_registrations.py::test_v1_history_keeps_status_and_resume_after_input_schema_tightening',
    'tests/test_autopilot_handoff.py::test_owner_run_reservation_publication_cut_retains_original_and_stop',
    'tests/test_composition_invocations.py::test_pilot_a_branch_completion_corroborates_its_own_reservation',
)


def pytest_addoption(parser):
    parser.addoption('--ci-results', default='ci-results', help='Fresh CI observation directory')
    parser.addoption('--ci-group', type=int, default=None, help='Configured group index')
    parser.addoption('--ci-groups', default=str(Path(__file__).with_name('linux-groups.json')),
                     help='Explicit file and node-shard groups')
    parser.addoption('--ci-excluded', action='append', default=[], help='Platform-excluded test file')
    parser.addoption('--ci-shard', type=int, nargs=2, metavar=('COUNT', 'INDEX'), help='Shard of collected nodes')
    parser.addoption('--ci-smoke', action='store_true', help='Run the cross-platform smoke preset')


def pytest_configure(config):
    if config.getoption('--ci-smoke'):
        config.args[:] = SMOKE_TESTS
    observer = PhaseLog(Path(config.getoption('--ci-results')), config.getoption('--ci-group'),
                        Path(config.getoption('--ci-groups')))
    config.pluginmanager.register(observer, 'ergora-ci-phase-log')


def pytest_make_parametrize_id(val, argname):
    # The bearer validator generates this sample at import time. Keep its CI node ID stable.
    if argname == 'valid_token' and isinstance(val, str) and re.fullmatch(r'[0-9a-f]{48}', val):
        return 'generated-token'
    return None


def _bucket(nodeid, count):
    return int.from_bytes(hashlib.sha256(nodeid.encode('utf-8')).digest(), 'big') % count


def _parse_group_entry(entry):
    if isinstance(entry, str):
        return entry, 0, 1, True
    if isinstance(entry, dict) and set(entry) == {'file', 'shard', 'shards'}:
        name, shard, count = entry['file'], entry['shard'], entry['shards']
        if isinstance(name, str) and type(shard) is int and type(count) is int and 0 <= shard < count:
            return name, shard, count, False
    raise pytest.UsageError(f'Invalid CI group entry: {entry}')


def _group_assignments(groups):
    assignments = {}
    for index, group in enumerate(groups):
        for entry in group:
            name, shard, count, whole = _parse_group_entry(entry)
            assignment = assignments.setdefault(name, {'whole': whole, 'count': count, 'groups': {}})
            if assignment['groups'] and (assignment['whole'] or whole):
                raise pytest.UsageError(f'CI groups assign a whole file more than once: {name}')
            if assignment['count'] != count or shard in assignment['groups']:
                raise pytest.UsageError(f'CI file shards disagree or repeat: {name}')
            assignment['groups'][shard] = index
    for name, assignment in assignments.items():
        if set(assignment['groups']) != set(range(assignment['count'])):
            raise pytest.UsageError(f'CI file shards are incomplete: {name}')
    return assignments


def _group_assignments_for_collection(groups, config, items):
    assignments = _group_assignments(groups)
    missing = [name for name in assignments if not (config.rootpath / name).is_file()]
    if missing:
        raise pytest.UsageError(f'CI groups reference missing files: {missing}')
    paths = {item.path.relative_to(config.rootpath).as_posix() for item in items}
    unknown = paths - assignments.keys()
    if unknown:
        raise pytest.UsageError(f'Add collected files to CI groups: {sorted(unknown)}')
    uncollected = assignments.keys() - paths - set(config.getoption('--ci-excluded'))
    if uncollected:
        raise pytest.UsageError(f'CI groups reference files without collected tests: {sorted(uncollected)}')
    return {name: assignments[name] for name in paths}


def _configured_partition(groups, config, items):
    assignments = _group_assignments_for_collection(groups, config, items)
    shard_counts = {name: dict.fromkeys(assignment['groups'], 0) for name, assignment in assignments.items()}
    group_counts = [0] * len(groups)
    indexes = []
    for item in items:
        name = item.path.relative_to(config.rootpath).as_posix()
        assignment = assignments[name]
        shard = _bucket(item.nodeid, assignment['count'])
        index = assignment['groups'][shard]
        shard_counts[name][shard] += 1
        group_counts[index] += 1
        indexes.append(index)
    empty = [(name, shard) for name, counts in shard_counts.items() for shard, count in counts.items() if count == 0]
    if empty:
        raise pytest.UsageError(f'CI file shards contain no tests: {empty}')
    empty_groups = [index for index, count in enumerate(group_counts) if count == 0]
    if empty_groups:
        raise pytest.UsageError(f'CI groups contain no tests: {empty_groups}')
    return indexes, shard_counts, group_counts


class PhaseLog:
    def __init__(self, directory, group, groups_file):
        directory.mkdir(parents=True, exist_ok=True)
        self.directory = directory
        self.group = group
        self.groups_file = groups_file
        self.skips = []
        self.empty_shard = False
        self.started = time.monotonic()
        self.stream = (directory / 'phases.jsonl').open('x', encoding='utf-8', buffering=1)
        self.emit('identity', python=sys.version, executable=sys.executable, pid=os.getpid(), group=group,
                  plugin_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())

    def emit(self, event, **fields):
        self.stream.write(json.dumps({'elapsed': time.monotonic() - self.started,
                                      'event': event, **fields}) + '\n')

    def _group_partition(self, config, items):
        raw = self.groups_file.read_bytes()
        groups = json.loads(raw)['linux_groups']
        (self.directory / 'linux-groups.json').write_bytes(raw)
        if not 0 <= self.group < len(groups):
            raise pytest.UsageError(f'CI group {self.group} outside configured range')
        indexes, counts, group_counts = _configured_partition(groups, config, items)
        self.emit('partition', groups_sha256=hashlib.sha256(raw).hexdigest(), group_count=len(groups),
                  group_counts=group_counts)
        self.emit('shards', counts=counts, group_counts=group_counts)
        return indexes

    def _shard_partition(self, nodeids, count, index):
        if not 0 <= index < count:
            raise pytest.UsageError('CI shard index must be between zero and the shard count minus one')
        counts = [0] * count
        indexes = [_bucket(nodeid, count) for nodeid in nodeids]
        for bucket in indexes:
            counts[bucket] += 1
        self.empty_shard = bool(nodeids) and counts[index] == 0
        self.emit('partition', shard=index, shard_count=count, shard_counts=counts)
        return indexes

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, config, items):
        nodeids = [item.nodeid for item in items]
        self.emit('coverage', all_nodeids=nodeids)
        if len(nodeids) != len(set(nodeids)):
            raise pytest.UsageError('CI collection repeats test node IDs')
        shard = config.getoption('--ci-shard')
        if shard is not None:
            count, index = shard
            indexes = self._shard_partition(nodeids, count, index)
        elif self.group is not None:
            index = self.group
            indexes = self._group_partition(config, items)
        else:
            return
        selected, deselected = [], []
        for item, assigned in zip(items, indexes, strict=True):
            (selected if assigned == index else deselected).append(item)
        items[:] = selected
        config.hook.pytest_deselected(items=deselected)

    def _record_skip(self, report, when):
        if report.skipped:
            self.skips.append({'nodeid': report.nodeid, 'when': when,
                               'reason': getattr(report, 'wasxfail', report.longreprtext),
                               'xfail': hasattr(report, 'wasxfail')})

    def pytest_collectreport(self, report):
        self._record_skip(report, 'collection')
        if report.failed or report.skipped:
            self.emit('collection', nodeid=report.nodeid, outcome=report.outcome, detail=report.longreprtext)

    def pytest_collection_finish(self, session):
        self.emit('collected', nodeids=[item.nodeid for item in session.items])

    def pytest_runtest_logstart(self, nodeid, location):
        self.emit('start', nodeid=nodeid)

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtest_setup(self, item):
        self.emit('phase-start', nodeid=item.nodeid, when='setup')
        return (yield)

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtest_call(self, item):
        self.emit('phase-start', nodeid=item.nodeid, when='call')
        return (yield)

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_runtest_teardown(self, item):
        self.emit('phase-start', nodeid=item.nodeid, when='teardown')
        return (yield)

    def pytest_runtest_logreport(self, report):
        self._record_skip(report, report.when)
        self.emit('phase', nodeid=report.nodeid, when=report.when,
                  report_type=f'{type(report).__module__}.{type(report).__qualname__}',
                  outcome=report.outcome, seconds=report.duration,
                  failure=report.longreprtext if report.failed else None)

    def pytest_sessionfinish(self, session, exitstatus):
        if self.empty_shard and exitstatus == pytest.ExitCode.NO_TESTS_COLLECTED:
            exitstatus = session.exitstatus = pytest.ExitCode.OK
        self.emit('finish', exitstatus=int(exitstatus))
        (self.directory / 'skip-summary.json').write_text(
            json.dumps({'count': len(self.skips), 'skips': self.skips}, indent=2) + '\n', encoding='utf-8')

    def pytest_unconfigure(self, config):
        self.stream.close()
