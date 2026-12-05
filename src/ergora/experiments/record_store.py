"""Execution capabilities, source manifests, owner locks, and durable chain readers."""

import hashlib
import json
import os
import re
import stat
import sys
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import ergora.configuration.installation as native_resources
from ergora._paths import PACKAGE_ROOT
from ergora.experiments.comparison import _frozen_cycle_materials, _frozen_stage_sources, validate_budget_binding
from ergora.experiments.record_fields import (
    ARTIFACT_LIMIT,
    D_SCOPE,
    FULL_TRACKING_CHECKPOINT,
    GATE_SOURCES,
    LIMIT,
    MEASUREMENT_SOURCES,
    PROTOCOL,
    _canonical_sha,
    _cpu_context_references,
    _digest,
    _exact,
    _fd,
    _match,
    _process,
    managed_attempt,
    managed_operation,
    read_raw,
    sync_directories,
)
from ergora.runtime import processes
from ergora.storage.assets import decode_record as _decode_record


def _native_record_tools():
    from ergora.execution.registered import slug
    from ergora.storage import file_exchange as adapter
    from ergora.storage.assets import canonical_sha256 as canonical_sha

    return slug, adapter, canonical_sha


def _capability(capability: dict) -> None:
    """Check saved identity only; history never requires the current installation."""
    _exact(capability, ('protocol', 'admission_protocol', 'descriptor_sha256', 'installation',
        'native_python', 'cycle_ready_sha256', 'gate_sources'), 'Execution capability')
    if (not all(isinstance(capability[key], str) and 0 < len(capability[key]) <= 128
                for key in ('protocol', 'admission_protocol'))
            or not isinstance(capability['gate_sources'], dict)
            or not 0 < len(capability['gate_sources']) <= 256):
        raise ValueError('Unsupported complete execution capability')
    from ergora.experiments.materials import relative

    for name in capability['gate_sources']:
        relative(name)
    for digest in (*capability['gate_sources'].values(), capability['descriptor_sha256'], capability['cycle_ready_sha256']):
        _digest(digest)
    installation = Path(capability['installation'])
    if not installation.is_absolute() or capability['native_python'] != str(installation / '.venv/bin/python'):
        raise ValueError('Execution capability has no exact native interpreter')


def _current_capability(capability: dict) -> None:
    """Current effects require the entire current source and admission contract."""
    _capability(capability)
    if (capability['protocol'] != PROTOCOL or capability['admission_protocol'] != native_resources.TRAINING_PROTOCOL
            or set(capability['gate_sources']) != set(GATE_SOURCES)):
        raise ValueError('Current execution source coverage is incomplete or unsupported')


def observe_source_manifest(capability: dict | None, manifest: dict | None, protocol_raw: bytes | None,
                            descriptor_raw: bytes | None) -> dict:
    """Verify saved source declarations as data; never execute an archived module."""
    import ast

    result = {'state': 'unavailable', 'capability_sha256': None,
              'declared_gate_sources_sha256': None, 'reasons': []}
    if capability is None:
        result['reasons'] = ['source_manifest_unavailable']
        return result
    _capability(capability)
    result['capability_sha256'] = _canonical_sha(capability)
    if manifest is None:
        result['reasons'] = ['source_manifest_unavailable']
        return result
    associations = ('capability_sha256', 'protocol_source_ref', 'native_descriptor_ref')
    _exact(manifest, ('schema_version', 'kind', 'gate_sources',
        *(key for key in associations if isinstance(manifest, dict) and key in manifest)),
        'Saved execution source manifest')
    canonical_sha = _canonical_sha

    if (type(manifest['schema_version']) is not int or manifest['schema_version'] != 1
            or manifest['kind'] != 'training-execution-source-manifest'
            or manifest.get('capability_sha256') not in (None, canonical_sha(capability))
            or manifest['gate_sources'] != capability['gate_sources']
            or (descriptor_raw is not None and hashlib.sha256(descriptor_raw).hexdigest() != capability['descriptor_sha256'])):
        raise ValueError('Saved execution source manifest differs from its original capability')
    for key, name, raw in (('protocol_source_ref', 'baseline-reference-protocol-source.py.txt', protocol_raw),
                           ('native_descriptor_ref', 'baseline-reference-native-descriptor.json', descriptor_raw)):
        if manifest.get(key) is None:
            continue
        _exact(manifest[key], ('path', 'sha256', 'bytes'), 'Saved source artifact reference')
        _digest(manifest[key]['sha256'])
        if (type(manifest[key]['bytes']) is not int or manifest[key]['bytes'] < 0 or manifest[key]['path'] != name
                or (raw is not None and manifest[key] != {
                    'path': name, 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)})):
            raise ValueError('Saved source artifact reference differs from its original bytes')

    if (protocol_raw is None or descriptor_raw is None
            or any(manifest.get(key) is None for key in associations)):
        result['reasons'] = ['source_manifest_unavailable']
        return result
    descriptor = _decode_record(descriptor_raw)
    if 'comparator_sha256' in descriptor:
        matches = descriptor['comparator_sha256'] == capability['gate_sources'].get('data/training/compare_runs.py')
    else:
        # Historical descriptors name a reference manifest by its content digest.
        historical = [digest for name, digest in capability['gate_sources'].items()
                      if Path(name).parent == Path('data') and Path(name).stem.split('-') == ['reference', 'manifest']]
        matches = historical == [descriptor.get('reference_manifest_sha256')]
    if descriptor.get('protocol_id') != capability['admission_protocol'] or not matches:
        raise ValueError('Saved native descriptor differs from its original source manifest')
    declarations = {}
    try:
        for node in ast.parse(protocol_raw).body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id in ('PROTOCOL', 'GATE_SOURCES'):
                        if target.id in declarations:
                            raise ValueError('Ambiguous saved source declaration')
                        declarations[target.id] = ast.literal_eval(node.value)
    except (SyntaxError, ValueError, TypeError, MemoryError, RecursionError):
        result['reasons'] = ['reader_unsupported']
        return result
    names = declarations.get('GATE_SOURCES')
    if (not isinstance(declarations.get('PROTOCOL'), str) or not isinstance(names, tuple | list)
            or not all(isinstance(name, str) for name in names)):
        result['reasons'] = ['reader_unsupported']
        return result
    if (declarations.get('PROTOCOL') != capability['protocol'] or len(names) != len(set(names))
            or set(names) != set(capability['gate_sources'])):
        raise ValueError('Saved execution source declaration is incomplete or mismatched')
    protocol_sha = hashlib.sha256(protocol_raw).hexdigest()
    if sum(capability['gate_sources'][name] == protocol_sha for name in names) != 1:
        result['reasons'] = ['reader_unsupported']
        return result
    return {**result, 'state': 'verified', 'capability_sha256': canonical_sha(capability),
            'declared_gate_sources_sha256': canonical_sha(manifest['gate_sources'])}


def owner_record(value: dict) -> dict:
    common = ('schema_version', 'intent_sha256', 'authorization_sha256', 'pid', 'start_ticks', 'boot_id', 'context_sha256')
    version = value.get('schema_version')
    if type(version) is not int or version not in (1, 2):
        raise ValueError('Unsupported original budget owner schema')
    fields = (*common, 'execution_capability', *(('cpu_context',) if 'cpu_context' in value else ())) if version == 2 else common
    _exact(value, fields, 'Budget owner')
    for name in ('intent_sha256', 'authorization_sha256', 'context_sha256'):
        _digest(value[name])
    _process({key: value[key] for key in ('pid', 'start_ticks', 'boot_id')})
    if version == 2 and value['execution_capability'] is not None:
        _capability(value['execution_capability'])
    if 'cpu_context' in value:
        _cpu_context_references(value['cpu_context'])
    return value


def validate_owner_context(context, owner):
    """Bind current consumers to the same original owner and its saved CPU refs."""
    from ergora.experiments.materials import cpu_contract

    owner_record(owner)
    contract = cpu_contract(context['intent']['observation']['experiment']['manifest'])
    if contract is not None:
        if 'cpu_context' not in owner or 'cpu_context' not in context:
            raise ValueError('Typed CPU owner lacks its original persisted context references')
        _match(context['cpu_context'], owner['cpu_context'], 'Original owner CPU context references')
    elif 'cpu_context' in owner or 'cpu_context' in context:
        raise ValueError('CPU owner context is present without its original typed contract')
    if _canonical_sha(context) != owner['context_sha256']:
        raise ValueError('Complete execution context differs from the original owner')


def owner_active(path: Path, expected: dict) -> bool:
    """Observe the same live owner and both existing locks; never create one."""
    import fcntl

    try:
        value = owner_record(_decode_record(read_raw(path)))
        if value.get('execution_capability') is not None:
            _current_capability(value['execution_capability'])
        _match(value, expected, 'Original live owner')
        _match(processes.identity(value['pid']), {key: value[key] for key in ('pid', 'start_ticks', 'boot_id')}, 'Live process')
        with os.fdopen(_fd(path.parent / 'lock'), 'rb') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                with os.fdopen(_fd(path.parent / 'initializing.lock'), 'rb') as ready:
                    try:
                        fcntl.flock(ready, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    except BlockingIOError:
                        return False
                return True
    except (OSError, ValueError):
        return False
    return False


def validate_sources(capability: dict) -> None:
    _current_capability(capability)
    for name, expected in capability['gate_sources'].items():
        if hashlib.sha256(read_raw(PACKAGE_ROOT / name)).hexdigest() != expected:
            raise ValueError('Original execution gate source changed: ' + name)
    _validate_source_payload(capability)
    for name, expected in capability['gate_sources'].items():
        if hashlib.sha256(read_raw(PACKAGE_ROOT / name)).hexdigest() != expected:
            raise ValueError('Original execution gate source changed: ' + name)
    if not Path(capability['native_python']).is_file():
        raise ValueError('Original native interpreter is unavailable')


def _validate_source_payload(capability):
    """Check only the static selected native/reference payload; return no authority."""
    _current_capability(capability)
    installation = native_resources.validate_installation(Path(capability['installation']), training=True)
    raw = read_raw(installation / 'ergora-native-runtime.json', 65_536)
    declared = native_resources.training_descriptor(raw)
    if (declared['protocol_id'] != capability['admission_protocol']
            or hashlib.sha256(raw).hexdigest() != capability['descriptor_sha256']):
        raise ValueError('Original native execution descriptor changed')
    if not Path(capability['native_python']).is_file():
        raise ValueError('Original native interpreter is unavailable')


class CycleAdmission:
    """A parent's irreversible veto, not a grant to start or execute training.

    Callers validate their complete source and clock before using this permit.
    All storage operations may block; live owners must supervise their caller.
    """

    def __init__(self, directory: Path, authorization: dict):
        if type(authorization['schema_version']) is not int or authorization['schema_version'] != 5:
            raise ValueError('Controller admission requires explicit birth-time consent')
        self.directory, self.authorization = directory, authorization
        self.folder = directory / 'controller'
        self.lock = self.folder / 'admission.lock'
        self.stop = self.folder / 'stop.json'
        self.identity = {'schema_version': 1, 'kind': 'training-cycle-stop',
            'protocol': authorization['controller']['protocol'], 'control_home': authorization['control_home'],
            'project': authorization['project'], 'cycle_id': authorization['cycle_id'],
            'input_sha256': authorization['input_sha256'], 'authorization_sha256': authorization['sha256'],
            'actor_id': authorization['controller']['actor_id']}

    @staticmethod
    def _sha(value):
        # This boundary also runs in the dependency-isolated native interpreter.
        return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
            separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()

    def _authorization(self):
        saved = _decode_record(read_raw(self.directory / 'authorization.json'))
        if self._sha(saved) != self._sha(self.authorization):
            raise ValueError('Original controller authorization changed')

    @contextmanager
    def _locked(self, *, shared):
        import fcntl

        with os.fdopen(_fd(self.lock), 'rb') as lock:
            if lock.read(1):
                raise ValueError('Controller admission requires its ordinary empty original lock')
            fcntl.flock(lock, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
            yield

    def validate_lock(self, *, synchronize=False):
        with os.fdopen(_fd(self.lock), 'rb') as lock:
            if lock.read(1):
                raise ValueError('Controller admission requires its ordinary empty original lock')
            if synchronize:
                os.fsync(lock.fileno())
                sync_directories(self.folder, self.directory)

    def check(self):
        """Recheck under an existing permit immediately before the original action."""
        self._authorization()
        try:
            self.stop.lstat()
        except FileNotFoundError:
            return
        raise ValueError('Controller stop is visible; no new training action is admitted')

    @contextmanager
    def permission(self):
        """Try one shared permit without waiting, creating files or extending time."""
        with self._locked(shared=True):
            self.check()
            yield self

    def intent_record(self):
        """Generate the same complete parent identity for producer and consumers."""
        authorization, controller = self.authorization, self.authorization['controller']
        workflow_input = {name: authorization[name] for name in
            ('control_home', 'project', 'cycle_id', 'input_sha256')}
        workflow_input.update(protocol=controller['protocol'], authorization_sha256=authorization['sha256'])
        return {**workflow_input, 'schema_version': 1, 'kind': 'training-cycle-controller-intent',
            'project_revision': authorization['project_revision'], 'workflow_id': controller['workflow_id'],
            'task_queue': controller['task_queue'], 'workflow_input': workflow_input}

    def controller_intent(self):
        try:
            intent = _decode_record(read_raw(self.folder / 'intent.json'))
        except FileNotFoundError:
            return None
        if self._sha(intent) != self._sha(self.intent_record()):
            raise ValueError('Controller intent differs from its complete original authorization')
        return intent

    def _intent_sha(self):
        intent = self.controller_intent()
        return self._sha(intent) if intent is not None else None

    def attempt_record(self, intent):
        return {'schema_version': 1, 'intent_sha256': self._sha(intent),
            'workflow_id': intent['workflow_id'], 'workflow_input_sha256': self._sha(intent['workflow_input'])}

    def receipt_record(self, intent, run_id):
        if not isinstance(run_id, str) or not 1 <= len(run_id) <= 128 or run_id.strip() != run_id:
            raise ValueError('Controller receipt requires the exact nonempty original run ID')
        return {**self.attempt_record(intent), 'run_id': run_id}

    def rejection_record(self, intent, reason, run_id):
        if reason not in ('preexisting_run', 'lookup_rejected', 'start_conflict'):
            raise ValueError('Unsupported controller ownership rejection')
        if reason == 'preexisting_run' or run_id is not None:
            value = self.receipt_record(intent, run_id)
        else:
            value = {**self.attempt_record(intent), 'run_id': None}
        if reason == 'lookup_rejected' and run_id is not None:
            raise ValueError('Rejected controller lookup has no authenticated run ID')
        return {**value, 'reason': reason}

    def submission(self):
        """Read immutable delivery facts; neither a runtime query nor execution authority."""
        records = {}
        # A concurrent publisher adds completion only after its attempt and intent.
        for name in ('receipt', 'rejection', 'attempt'):
            try:
                records[name] = _decode_record(read_raw(self.folder / (name + '.json')))
            except FileNotFoundError:
                records[name] = None
        intent = self.controller_intent()
        attempt, receipt, rejection = (records[name] for name in ('attempt', 'receipt', 'rejection'))
        if intent is None and any(value is not None for value in records.values()):
            raise ValueError('Controller delivery facts have no original complete intent')
        if attempt is not None and self._sha(attempt) != self._sha(self.attempt_record(intent)):
            raise ValueError('Controller binding differs from its original complete attempt')
        if receipt is not None and (attempt is None
                or self._sha(receipt) != self._sha(self.receipt_record(intent, receipt.get('run_id')))):
            raise ValueError('Controller binding differs from its original fixed-run receipt')
        if rejection is not None:
            reason = rejection.get('reason')
            if (receipt is not None or (attempt is not None) != (reason == 'start_conflict')
                    or self._sha(rejection) != self._sha(self.rejection_record(intent, reason, rejection.get('run_id')))):
                raise ValueError('Controller ownership rejection conflicts with its original checkpoint')
        return {'status': 'not_prepared' if intent is None else 'rejected' if rejection is not None else
                'submitted' if receipt is not None else 'unknown' if attempt is not None else 'prepared',
            'workflow_id': self.authorization['controller']['workflow_id'], 'intent': intent,
            'intent_sha256': self._sha(intent) if intent is not None else None,
            'run_id': receipt['run_id'] if receipt is not None else None,
            'attempt_saved': attempt is not None, 'result_saved': receipt is not None,
            'reason': rejection['reason'] if rejection is not None else None,
            'conflicting_run_id': rejection['run_id'] if rejection is not None else None}

    def _bound_selection(self, binding, plan):
        """Bind a real controller selection before or after its child is born."""
        validate_budget_binding(binding)
        if 'controller' not in binding:
            raise ValueError('Controller authorization requires complete controller binding and final admission gates')
        controller = binding['controller']
        saved = self.submission()
        parent = saved['intent']
        if parent is None:
            raise ValueError('Controller binding has no original complete intent')
        expected = self.attempt_record(parent)
        if not saved['attempt_saved']:
            raise ValueError('Controller binding differs from its original complete attempt')
        if not saved['result_saved'] or saved['run_id'] != controller['run_id']:
            raise ValueError('Controller binding differs from its original fixed-run receipt')
        authorization = self.authorization
        if (binding['cycle_id'] != authorization['cycle_id']
                or binding['authorization_sha256'] != authorization['sha256']
                or controller['protocol'] != 'ergora-training-cycle'
                or controller['protocol'] != parent['protocol']
                or controller['workflow_id'] != parent['workflow_id']
                or controller['intent_sha256'] != expected['intent_sha256']
                or controller['ordinal'] >= len(plan['admissions'])):
            raise ValueError('Controller binding differs from its original authorization or selected position')
        _frozen_cycle_materials(plan, self.directory)
        _frozen_stage_sources(plan)
        selected = plan['admissions'][controller['ordinal']]
        expected_operation = 'training-screen' if authorization['controller']['execution_scope'] == D_SCOPE else 'full-verify'
        if (authorization['controller']['execution_scope'] != plan['definition']['execution_scope'] or
                selected['observation']['experiment']['manifest']['execution']['operation'] != expected_operation):
            raise ValueError('Controller birth cannot acquire a different prepared stage execution scope')
        return parent, selected

    def bind(self, intent, plan):
        """Bind one original selected start to its complete parent receipt."""
        parent, selected = self._bound_selection(intent['budget'], plan)
        if (selected['experiment_id'] != intent['experiment_id']
                or self._sha(selected['observation']) != self._sha(intent['observation'])):
            raise ValueError('Controller binding differs from its complete original selected admission')
        return parent

    def _stop_record(self, value):
        _exact(value, (*self.identity, 'controller_intent_sha256', 'reason', 'requested_at'), 'Controller stop')
        if value['controller_intent_sha256'] is not None:
            _digest(value['controller_intent_sha256'])
        if value['controller_intent_sha256'] != self._intent_sha():
            raise ValueError('Controller stop differs from its original controller intent')
        if not isinstance(value['reason'], str) or not value['reason'].strip():
            raise ValueError('Controller stop requires a nonempty reason')
        try:
            requested = datetime.fromisoformat(value['requested_at'])
            if requested.utcoffset() != timedelta(0) or requested.isoformat() != value['requested_at']:
                raise ValueError('Controller stop requires its complete UTC time')
        except TypeError as error:
            raise ValueError('Controller stop requires its complete UTC time') from error
        expected = {**value, **self.identity}
        if self._sha(expected) != self._sha(value):
            raise ValueError('Controller stop differs from its original authorization')
        return value

    def observe(self, *, synchronize=False, drain=False):
        """Keep visibility, durable bytes, parent permits and subtree stop separate."""
        observed: dict[str, Any] = {'stop_visible': None, 'identity_matches': None, 'record': None, 'record_sha256': None,
            'stop_durable': None, 'admission_drained': None, 'executor_stop_confirmed': None, 'reason': None}
        try:
            self.stop.lstat()
        except FileNotFoundError:
            return {**observed, 'stop_visible': False}
        except OSError as error:
            return {**observed, 'reason': str(error)}
        observed['stop_visible'] = True
        try:
            self._authorization()
            with os.fdopen(_fd(self.stop), 'rb') as stream:
                raw = stream.read(LIMIT + 1)
                if len(raw) > LIMIT:
                    raise ValueError('Complete controller stop exceeds its read capacity')
                value = self._stop_record(_decode_record(raw))
                observed.update(identity_matches=True, record=value, record_sha256=hashlib.sha256(raw).hexdigest())
                if synchronize or drain:
                    os.fsync(stream.fileno())
                    sync_directories(self.folder, self.directory)
                    observed['identity_matches'] = False
                    self._authorization()
                    with os.fdopen(_fd(self.stop), 'rb') as again:
                        original, current = os.fstat(stream.fileno()), os.fstat(again.fileno())
                        if ((original.st_dev, original.st_ino) != (current.st_dev, current.st_ino)
                                or again.read(LIMIT + 1) != raw):
                            raise ValueError('Controller stop changed during durable observation')
                    self._stop_record(value)
                    observed['identity_matches'] = True
                    observed['stop_durable'] = True
        except (OSError, ValueError) as error:
            if observed['identity_matches'] is None:
                observed['identity_matches'] = False
            return {**observed, 'reason': str(error)}
        if drain:
            try:
                with self._locked(shared=False):
                    after = self.observe(synchronize=True)
                    if after['stop_durable'] is True and after['record_sha256'] == observed['record_sha256']:
                        after['admission_drained'] = True
                    else:
                        after['reason'] = after['reason'] or 'Controller stop changed before parent admission drained'
                    return after
            except (OSError, ValueError) as error:
                observed['reason'] = str(error) or 'Original parent admission permits remain active'
        return observed

    def request_stop(self, reason):
        """Publish the veto before fsync; never repair or replace an existing path."""
        self._authorization()
        try:
            self.validate_lock()
        except FileNotFoundError as error:
            # Live birth checks can fail before the admission lock is born.
            # A genuine null intent still permits a veto, never an execution
            # permit or a synthesized lock/drain observation.
            if error.filename != str(self.lock) or self.controller_intent() is not None:
                raise
            self.folder.mkdir(mode=0o700, exist_ok=True)
            details = self.folder.lstat()
            if not stat.S_ISDIR(details.st_mode) or getattr(details, 'st_file_attributes', 0) & 0x400:
                raise ValueError('Controller stop requires an ordinary original directory') from error
        try:
            self.stop.lstat()
        except FileNotFoundError:
            pass
        else:
            return self.observe(synchronize=True, drain=True)
        value = {**self.identity, 'controller_intent_sha256': self._intent_sha(),
            'reason': reason, 'requested_at': datetime.now(UTC).isoformat()}
        self._stop_record(value)
        raw = (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + '\n').encode('utf-8')
        if len(raw) > LIMIT:
            raise ValueError('Complete controller stop exceeds its publication capacity')
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
        try:
            descriptor = os.open(self.stop, flags, 0o600)
        except FileExistsError:
            return self.observe(synchronize=True, drain=True)
        try:
            with os.fdopen(descriptor, 'wb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            sync_directories(self.folder, self.directory)
        except OSError as error:
            return {**self.observe(), 'reason': 'Controller stop durability is unconfirmed: ' + str(error)}
        return self.observe(synchronize=True, drain=True)


class ExecutionRecords:
    """Read and bind one original chain without importing application state or SDKs."""

    def __init__(self, project: dict, ident: str, home: str):
        slug, adapter, canonical_sha = _native_record_tools()

        self.project, self.ident, self.home, self.sha, self.adapter = project, slug(ident), home, canonical_sha, adapter
        self.execution = project['registration']['definition']['execution']
        self.root, self.config = (Path(self.execution[key]) for key in ('state_directory', 'config_directory'))
        self.prefix = 'training/jobs/' + self.ident
        self.folder = adapter.safe_file(self.root, self.prefix + '/managed-execution')
        self.budget = adapter.safe_file(self.root, 'ergora/training-submissions/' + self.ident + '.budget')
        self.originals, self.records = {}, {}

    def document(self, path: Path, *, optional=False, limit=LIMIT):
        try:
            raw = read_raw(path, limit)
        except FileNotFoundError:
            if optional:
                return None
            raise
        self.originals[path] = raw
        return _decode_record(raw)

    def load(self):
        # Read descendants first so concurrent append-only publication is safe.
        self.records = {name: self.document(self.folder / (name + '.json'), optional=True)
                        for name in ('stopped', 'ack', 'attempt', 'launch', 'request')}
        self.intent = self.document(self.budget.parent / (self.ident + '.intent.json'), optional=True, limit=16 * LIMIT)
        self.owner = self.document(self.budget / 'owner.json', optional=True)
        if self.owner is not None:
            owner_record(self.owner)
        request = self.records['request']
        if request is None:
            if any(value is not None for value in self.records.values()):
                raise ValueError('Execution records have no original request')
            return self
        if self.intent is None or self.owner is None or self.owner.get('execution_capability') is None:
            raise ValueError('Execution request has no original capable owner and start intent')
        intent = self.intent
        common = ('schema_version', 'kind', 'protocol')
        _exact(request, (*common, 'control_home', 'project', 'project_revision', 'registration_sha256', 'execution',
            'experiment_id', 'job_id', 'workflow_id', 'run_id', 'start_intent_sha256', 'start_attempt_sha256',
            'start_receipt_sha256', 'authorization_sha256', 'owner_sha256', 'native_request_sha256',
            'native_request_semantic_sha256', 'confirmation', 'actor_id'), 'Execution request')
        if (type(request['schema_version']) is not int or type(request['project_revision']) is not int
                or request['project_revision'] < 1 or request['confirmation'] is not True
                or not isinstance(request['actor_id'], str) or not request['actor_id'].startswith('unix:')):
            raise ValueError('Execution request has invalid revision, confirmation or actor')
        expected = self.request_record(request['actor_id'])
        _match(request, expected, 'Execution request')
        _match({key: self.owner[key] for key in ('intent_sha256', 'authorization_sha256')},
            {'intent_sha256': self.sha(intent), 'authorization_sha256': request['authorization_sha256']}, 'Owner authorization')
        launch, attempt, ack, stopped = (self.records[name] for name in ('launch', 'attempt', 'ack', 'stopped'))
        if launch is not None:
            checkpoint = ({'evidence_checkpoint': FULL_TRACKING_CHECKPOINT}
                          if 'evidence_checkpoint' in launch else {})
            if checkpoint and managed_operation(intent) != 'full-verify':
                raise ValueError('Full tracking checkpoint requires its original full verification operation')
            _exact(launch, (*common, 'request_sha256', 'owner_sha256', 'authorization_sha256', 'clock_sha256',
                'launch_id', 'execution_phase_id', *checkpoint), 'Execution launch')
            for name in ('launch_id', 'execution_phase_id'):
                if not isinstance(launch[name], str) or re.fullmatch('[a-f0-9]{32}', launch[name]) is None:
                    raise ValueError('Execution launch has an invalid observation identity')
            _digest(launch['clock_sha256'])
            _match(launch, {'schema_version': 1, 'kind': 'training-execution-launch', 'protocol': PROTOCOL,
                'request_sha256': self.sha(request), 'owner_sha256': self.sha(self.owner),
                'authorization_sha256': request['authorization_sha256'], 'clock_sha256': launch['clock_sha256'],
                'launch_id': launch['launch_id'], 'execution_phase_id': launch['execution_phase_id'],
                **checkpoint}, 'Execution launch')
        if attempt is not None:
            if launch is None:
                raise ValueError('Execution attempt has no consumed launch')
            _process(attempt.get('supervisor'))
            _process(attempt.get('executor'))
            _match(attempt, managed_attempt(request, launch, attempt['supervisor'], attempt['executor'], self.sha),
                   'Execution attempt')
        if ack is not None:
            if attempt is None:
                raise ValueError('Execution ack has no matching attempt')
            _match(ack, {'schema_version': 1, 'kind': 'training-execution-ack', 'protocol': PROTOCOL,
                'attempt_sha256': self.sha(attempt), 'launch_sha256': self.sha(launch),
                'request_sha256': self.sha(request), 'owner_sha256': self.sha(self.owner),
                'executor': attempt['executor']}, 'Execution ack')
        if stopped is not None:
            if ack is None:
                raise ValueError('Execution stop has no complete attempt and ack')
            process = stopped.get('process')
            _exact(process, ('status', 'returncode', 'output'), 'Reaped process')
            assert isinstance(process, dict) and launch is not None and attempt is not None
            if (process['status'] not in ('succeeded', 'failed', 'cancelled', 'timed_out')
                    or (process['returncode'] is not None and type(process['returncode']) is not int)
                    or process['output'] != str(self.budget / ('observations/execute-' + launch['execution_phase_id']) / 'helper')):
                raise ValueError('Execution stop has no original process observation')
            stamp = datetime.fromisoformat(stopped['reaped_at'])
            if stamp.utcoffset() != timedelta(0) or stamp.isoformat() != stopped['reaped_at']:
                raise ValueError('Execution stop has no UTC reap observation')
            _match(stopped, {'schema_version': 1, 'kind': 'training-execution-stopped', 'protocol': PROTOCOL,
                'request_sha256': self.sha(request), 'launch_sha256': self.sha(launch),
                'attempt_sha256': self.sha(attempt), 'ack_sha256': self.sha(ack),
                'supervisor': attempt['supervisor'], 'process': process, 'reaped_at': stopped['reaped_at']}, 'Execution stop')
        return self

    def request_record(self, actor: str) -> dict:
        intent = self.intent
        start = self.document(self.budget.parent / (self.ident + '.attempt.json'))
        receipt = self.document(self.budget.parent / (self.ident + '.result.json'))
        self.native = self.document(self.root / self.prefix / 'request.json')
        _exact(self.native, ('schema_version', 'job_id', 'experiment', 'runner'), 'Native request')
        assert self.native is not None and intent is not None and receipt is not None
        if type(self.native['schema_version']) is not int or self.native['schema_version'] != 1:
            raise ValueError('Native request has an invalid schema')
        item = intent['observation']['experiment']
        expected_start = {'schema_version': 1, 'intent_sha256': self.sha(intent), 'workflow_id': intent['workflow_id'],
                          'spec_sha256': self.sha(item['spec'])}
        _match(start, expected_start, 'Original start attempt')
        if not isinstance(receipt.get('run_id'), str) or not 1 <= len(receipt['run_id']) <= 128:
            raise ValueError('Original start receipt has no exact run ID')
        _match(receipt, {**expected_start, 'run_id': receipt['run_id']}, 'Original start receipt')
        _match(self.native, {'schema_version': 1, 'job_id': 'local-perf-' + self.ident,
            'experiment': item['spec'], 'runner': item['current_runner']}, 'Complete native request')
        expected = {'schema_version': 1, 'kind': 'training-execution-request', 'protocol': PROTOCOL,
            'control_home': self.home, 'project': self.project['id'], 'project_revision': intent['project_revision'],
            'registration_sha256': self.project['registration']['sha256'], 'execution': self.execution,
            'experiment_id': self.ident, 'job_id': self.native['job_id'], 'workflow_id': intent['workflow_id'],
            'run_id': receipt['run_id'], 'start_intent_sha256': self.sha(intent), 'start_attempt_sha256': self.sha(start),
            'start_receipt_sha256': self.sha(receipt), 'authorization_sha256': intent['budget']['authorization_sha256'],
            'owner_sha256': self.sha(self.owner),
            'native_request_sha256': hashlib.sha256(self.originals[self.root / self.prefix / 'request.json']).hexdigest(),
            'native_request_semantic_sha256': self.sha(self.native), 'confirmation': True, 'actor_id': actor}
        return expected

    def gpu_lease_record(self, selection, request_id, request_sha256, lease_id, guard_identity):
        """Bind the exact resource request to the validated original managed attempt."""
        from ergora.runtime import gpu_pool

        gpu_pool.validate_lease_selection(selection)
        if self.records['ack'] is None or self.records['launch'] is None:
            raise ValueError('Local GPU lease has no complete original managed attempt and acknowledgement')
        if gpu_pool._lease_id(request_id) != lease_id:
            raise ValueError('Local GPU lease ID differs from its original request')
        _digest(request_sha256)
        _process(guard_identity)
        return {'schema_version': 1, 'kind': 'training-execution-local-gpu-lease',
                'execution_phase_id': self.records['launch']['execution_phase_id'],
                'attempt_sha256': hashlib.sha256(self.originals[self.folder / 'attempt.json']).hexdigest(),
                'session_id': selection['session_id'], 'request_id': request_id,
                'request_sha256': request_sha256, 'lease_id': lease_id, 'guard_identity': guard_identity}

    def requires_tracking_checkpoint(self):
        return (self.records['launch'] or {}).get('evidence_checkpoint') == FULL_TRACKING_CHECKPOINT

    def profile_capture_checkpoint(self, configuration_sha256, capture_sha256, ordinal):
        """Bind a saved diagnostic capture before the fixed renderer runs."""
        if self.records['ack'] is None:
            raise ValueError('Profile capture requires its original acknowledged managed attempt')
        for digest in (configuration_sha256, capture_sha256):
            _digest(digest)
        if type(ordinal) is not int or not 0 <= ordinal < 32:
            raise ValueError('Profile capture has an invalid original ordinal')
        return {'schema_version': 1, 'kind': 'training-profile-capture-checkpoint',
                'attempt_sha256': hashlib.sha256(self.originals[self.folder / 'attempt.json']).hexdigest(),
                'configuration_request_sha256': configuration_sha256, 'capture_sha256': capture_sha256,
                'capture_index': ordinal}

    def tracking_checkpoint(self, evidence_sha256, gate_report_sha256, archive_output_sha256):
        if self.records['ack'] is None or self.records['launch'] is None or not self.requires_tracking_checkpoint():
            raise ValueError('Tracking checkpoint requires its original committed full verification launch and attempt')
        for digest in (evidence_sha256, gate_report_sha256, archive_output_sha256):
            _digest(digest)
        return {'schema_version': 1, 'kind': 'training-full-tracking-attempt',
                'attempt_sha256': hashlib.sha256(self.originals[self.folder / 'attempt.json']).hexdigest(),
                'clock_sha256': self.records['launch']['clock_sha256'],
                'evidence_sha256': evidence_sha256, 'gate_report_sha256': gate_report_sha256,
                'archive_output_sha256': archive_output_sha256}

    def read_gpu_lease(self, raw):
        if self.records['ack'] is None:
            raise ValueError('Local GPU lease has no complete original managed attempt and acknowledgement')
        assert self.native is not None
        runner = self.native['runner']['configuration_readback'] or {}
        lease = _decode_record(raw)
        _match(lease, self.gpu_lease_record(runner.get('local_gpu_pool'), lease['request_id'],
                lease['request_sha256'], lease['lease_id'], lease['guard_identity']), 'Original local GPU lease binding')
        return lease

    def observe_gpu_lease(self):
        """Read the selected resource owner independently of native result and process stop."""
        from ergora.runtime import gpu_pool

        path = self.folder / 'gpu-lease.json'
        capability = (self.native['runner'].get('configuration_readback') or {}) if self.records['request'] and self.native is not None else {}
        selection = capability.get('local_gpu_pool')
        if selection is None and not (path.exists() or path.is_symlink()):
            return None
        result = {'status': 'unknown', 'release_ref': None, 'read_only': True}
        try:
            gpu_pool.validate_lease_selection(selection)
            assert isinstance(selection, dict)
            result['session_id'] = selection['session_id']
            try:
                raw = read_raw(path)
            except FileNotFoundError:
                return {**result, 'reason': 'Original GPU lease binding has not been observed'}
            lease = self.read_gpu_lease(raw)
            identity = {key: lease[key] for key in ('session_id', 'lease_id', 'request_id', 'request_sha256', 'attempt_sha256')}
            result.update(identity)
            observed = gpu_pool.observe_lease(selection['configuration'], selection['session_id'], lease['lease_id'])
            if observed['status'] in ('rejected', 'unavailable'):
                raise ValueError(observed['reason'])
            _match({key: observed[key] for key in identity}, identity, 'Resource owner original local GPU lease')
            if observed['release_ref'] is not None:
                _match(observed['release_ref']['guard_identity'], lease['guard_identity'], 'Original resource guard')
            if (read_raw(path) != raw or
                    read_raw(self.folder / 'attempt.json') != self.originals[self.folder / 'attempt.json']):
                raise ValueError('Original managed attempt or GPU lease binding changed during observation')
            return {**observed, 'read_only': True}
        except (EOFError, KeyError, OSError, TypeError, ValueError) as error:
            return {**result, 'reason': str(error)}

    def observe(self, *, durable: bool = False) -> dict:
        request, stopped = self.records['request'], self.records['stopped']
        result = {'status': 'not_requested' if request is None else 'stop_observed' if stopped else 'pending',
            'protocol': PROTOCOL, 'read_only': True, 'runtime_status': 'not_queried',
            'execution_authorized': False, 'execution_success': None,
            'reap_record_observed': stopped is not None, 'durable_stop_confirmed': None, 'executor_stop_confirmed': None,
            'owner': self.owner, 'records': self.records,
            'record_sha256': {name: self.sha(value) for name, value in self.records.items() if value is not None},
            'raw_sha256': {str(path): hashlib.sha256(raw).hexdigest() for path, raw in self.originals.items()}}
        if stopped is not None and durable:
            try:
                for path in self.originals:
                    descriptor = _fd(path)
                    try:
                        os.fsync(descriptor)
                    finally:
                        os.close(descriptor)
                sync_directories(self.folder, self.root)
                for path, raw in self.originals.items():
                    if read_raw(path, 16 * LIMIT) != raw:
                        raise ValueError('Original execution chain changed during durability observation')
                result.update(status='stopped', durable_stop_confirmed=True, executor_stop_confirmed=True,
                              durability_observed_at=datetime.now(UTC).isoformat())
            except (OSError, ValueError) as error:
                result['durability_reason'] = str(error)
        return result


def _round_sources(authorization, ready, owner):
    """Use birth sources; prepare has no owner capability until its one birth."""
    sources = authorization['measurement_sources']
    _exact(sources, MEASUREMENT_SOURCES, 'Original measurement sources')
    for expected in sources.values():
        _digest(expected)
    if owner is not None:
        capability = owner.get('execution_capability')
        if (capability is None or capability['cycle_ready_sha256'] != _canonical_sha(ready)
                or capability['installation'] != authorization['execution']['installation']):
            raise ValueError('Round candidate has no original ready-bound selected capability')
        _current_capability(capability)
        combined = {name: (expected, ARTIFACT_LIMIT) for name, expected in sources.items()}
        for name, expected in capability['gate_sources'].items():
            if name in combined and combined[name][0] != expected:
                raise ValueError('Overlapping measurement/gate source declarations conflict: ' + name)
            combined[name] = (expected, LIMIT)
        for name, (expected, limit) in combined.items():
            if hashlib.sha256(read_raw(PACKAGE_ROOT / name, limit)).hexdigest() != expected:
                raise ValueError('Original round source bytes changed: ' + name)
        _validate_source_payload(capability)
        for name, (expected, limit) in combined.items():
            if hashlib.sha256(read_raw(PACKAGE_ROOT / name, limit)).hexdigest() != expected:
                raise ValueError('Original round source changed during verification: ' + name)
        if not Path(capability['native_python']).is_file():
            raise ValueError('Original native interpreter is unavailable')
        return
    for name, expected in sources.items():
        if hashlib.sha256(read_raw(PACKAGE_ROOT / name, ARTIFACT_LIMIT)).hexdigest() != expected:
            raise ValueError('Original round measurement source bytes changed: ' + name)
    # The capability is born later, in the immutable owner.
    installation = native_resources.validate_installation(Path(authorization['execution']['installation']), training=True)
    read_raw(installation / 'ergora-native-runtime.json')
    for name, expected in sources.items():
        if hashlib.sha256(read_raw(PACKAGE_ROOT / name, ARTIFACT_LIMIT)).hexdigest() != expected:
            raise ValueError('Original round measurement source changed during verification: ' + name)


def inspect_main() -> None:
    """The frozen offline contract never imports a selected native installation."""
    payload = json.load(sys.stdin)
    chain = ExecutionRecords(payload['project'], payload['experiment_id'], payload['control_home']).load()
    if payload['operation'] == 'sources':
        capability = chain.owner.get('execution_capability') if chain.owner else None
        if capability is None:
            result = {'status': 'not_declared'}
        else:
            validate_sources(capability)
            result = {'status': 'matching'}
    else:
        result = chain.observe(durable=True)
        resource = chain.observe_gpu_lease()
        if resource is not None:
            result['local_gpu_lease'] = resource
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))


def screen_owner_reap_digest(registered, task):
    from ergora.storage.assets import canonical_sha256, decode_record

    locator = task['source']['locator']
    root = Path(registered['registration']['definition']['execution']['state_directory'])
    folder = root / 'training/jobs' / locator['experiment_id'] / 'managed-execution'
    raw = read_raw(folder / 'stopped.json')
    attempt = read_raw(folder / 'attempt.json')
    reap = decode_record(raw)
    if (hashlib.sha256(attempt).hexdigest() != locator['attempt_sha256']
            or reap.get('kind') != 'training-execution-stopped' or reap.get('protocol') != PROTOCOL
            or reap.get('attempt_sha256') != canonical_sha256(decode_record(attempt))):
        raise ValueError('Campaign screen notice requires the reap from its original native attempt')
    return hashlib.sha256(raw).hexdigest()
