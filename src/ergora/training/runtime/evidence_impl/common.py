"""Shared inventory readers, CPU applicability validators, and facade binding for training evidence."""

import hashlib
import os
from pathlib import Path
from types import ModuleType
from typing import Literal, NamedTuple, TypedDict, TypeVar, overload

import ergora.training.execution_protocol as protocol
from ergora.storage.assets import decode_record

_T = TypeVar('_T')
_FACADE: ModuleType | None = None


def bind_facade(module: ModuleType) -> None:
    """Register the public evidence facade for runtime attribute resolution."""
    global _FACADE
    _FACADE = module


def resolve(name: str, default: _T) -> _T:
    """Return a symbol from the bound public facade when available, falling back to default."""
    if _FACADE is not None:
        return getattr(_FACADE, name, default)
    return default


_PROFILE_RECEIPT_FIELDS = ('schema_version', 'kind', 'policy', 'policy_sha256', 'binding', 'managed', 'source',
                           'configuration_request_sha256', 'phase', 'tool', 'reader', 'source_operation', 'status',
                           'reason', 'captures', 'attempts', 'raw_bytes', 'derived_bytes', 'readback')


def _artifact_window(raw, item, payload):
    text = raw.decode('utf-8')
    if '\0' in text:
        raise ValueError('Selected artifact contains NUL; only UTF-8 text evidence is supported')
    offset = payload['offset']
    if offset > len(text):
        raise ValueError('Artifact character offset exceeds the original text length')
    stop = min(offset + payload['limit'], len(text))
    return {'path': item['path'], 'sha256': item['sha256'], 'bytes': len(raw), 'characters': len(text),
        'offset': offset, 'limit': payload['limit'], 'next_offset': stop if stop < len(text) else None, 'text': text[offset:stop]}


class _InventoryArtifact(TypedDict):
    root: str
    path: str
    bytes: int
    sha256: str


class _InventoriedFile(NamedTuple):
    # The packaged training executor also unpacks these four fields.
    raw: bytes
    device: int
    inode: int
    artifact: _InventoryArtifact | None


def _read_inventory_file(descriptor: int, limit: int) -> tuple[bytes, tuple[int, int], str]:
    with os.fdopen(descriptor, 'rb') as stream:
        details = os.fstat(stream.fileno())
        if details.st_size > limit:
            raise ValueError('capacity_exceeded: complete baseline reference inventory')
        chunks, length, digest = [], 0, hashlib.sha256()
        while chunk := stream.read(min(65_536, limit + 1 - length)):
            length += len(chunk)
            if length > limit:
                raise ValueError('capacity_exceeded: complete baseline reference inventory')
            chunks.append(chunk)
            digest.update(chunk)
    return b''.join(chunks), (details.st_dev, details.st_ino), digest.hexdigest()


class _Inventory:
    """One complete read, retaining original path/inode/raw identity until its final check."""

    def __init__(self):
        self.originals: dict[Path, _InventoriedFile] = {}
        self.absences: set[Path] = set()
        self.presence_guards: set[Path] = set()
        self.total = 0

    @overload
    def read(self, root, relative, label, expected=None, limit=1_048_576, *, evidence=True, optional: Literal[False] = False) -> bytes: ...

    @overload
    def read(self, root, relative, label, expected=None, limit=1_048_576, *, evidence=True, optional: Literal[True]) -> bytes | None: ...

    @overload
    def read(self, root, relative, label, expected=None, limit=1_048_576, *, evidence=True, optional: bool) -> bytes | None: ...

    def read(self, root, relative, label, expected=None, limit=1_048_576, *, evidence=True, optional: bool = False) -> bytes | None:
        import ergora.training.execution_protocol as protocol
        from ergora.training.materials import relative as canonical_relative

        path = Path(root) / canonical_relative(relative)
        if optional:
            self.presence_guards.add(path)
        try:
            descriptor = protocol._fd(path)
        except FileNotFoundError as error:
            if not optional:
                raise
            if path in self.originals:
                raise ValueError('archive_changed: original baseline reference file disappeared') from error
            self.absences.add(path)
            return None
        existing = self.originals.get(path)
        read_limit = min(limit, 64 * 1_048_576 - self.total) if existing is None else limit
        raw, (device, inode), digest = _read_inventory_file(descriptor, read_limit)
        if path in self.absences:
            raise ValueError('archive_changed: original baseline reference absence changed')
        if expected is not None and digest != expected:
            raise ValueError('archive_changed: original baseline reference digest differs: ' + relative)
        artifact: _InventoryArtifact | None = (
            {'root': label, 'path': relative, 'bytes': len(raw), 'sha256': digest} if evidence else None
        )
        if existing is not None:
            if existing.raw != raw or (existing.device, existing.inode) != (device, inode):
                raise ValueError('archive_changed: baseline reference path, inode or raw changed during inventory')
            if existing.artifact is None and artifact is not None:
                self.originals[path] = existing._replace(artifact=artifact)
            return raw
        self.total += len(raw)
        self.originals[path] = _InventoriedFile(raw, device, inode, artifact)
        return raw

    def confirm(self):
        import ergora.training.execution_protocol as protocol

        # Confirm presence guards only after all ordinary payload reads.
        ordered = sorted(self.originals.items(), key=lambda item: item[0] in self.presence_guards)
        for path, original in ordered:
            identity = (original.device, original.inode)
            with os.fdopen(protocol._fd(path), 'rb') as stream:
                details = os.fstat(stream.fileno())
                if ((details.st_dev, details.st_ino) != identity
                        or stream.read(len(original.raw) + 1) != original.raw):
                    raise ValueError('archive_changed: baseline reference path, inode or raw bytes changed')
                current = path.stat(follow_symlinks=False)
                if (current.st_dev, current.st_ino) != identity:
                    raise ValueError('archive_changed: baseline reference path changed during final read')
        # Check relevant absences last, including late dangling links/FIFOs.
        for path in self.absences:
            try:
                path.lstat()
            except FileNotFoundError:
                continue
            raise ValueError('archive_changed: original baseline reference absence became visible')

    def index(self) -> list[_InventoryArtifact]:
        entries = (item.artifact for item in self.originals.values())
        return sorted((entry for entry in entries if entry is not None), key=lambda entry: (entry['root'], entry['path']))


def _cpu_observations(observations):
    """The supported diagnostic source must actually describe a CPU-only workload."""
    proof = {}
    for arm in ('baseline', 'candidate'):
        observed = observations.get(arm) if isinstance(observations, dict) else None
        layout = observed.get('workload', {}).get('layout') if isinstance(observed, dict) else None
        if not isinstance(observed, dict) or not isinstance(layout, dict) or layout.get('kind') != 'cpu-single-process':
            raise ValueError('unsupported: diagnostic source has no actual CPU single-process workload observation')
        proof[arm] = {'layout': layout, 'source_sha256': observed.get('source_sha256')}
    return proof


def validate_cpu_applicability(baseline, *, observations=None, screen=None):
    """Consume authenticated original CPU facts; configuration alone grants no GPU work."""
    from ergora.training.materials import observation_sha256

    reference = baseline.get('reference') if isinstance(baseline, dict) else None
    receipt = reference.get('receipt') if isinstance(reference, dict) else None
    environment = receipt.get('environment') if isinstance(receipt, dict) else None
    observed = environment.get('observed') if isinstance(environment, dict) else None
    layout = receipt.get('baseline', {}).get('workload', {}).get('layout') if isinstance(receipt, dict) else None
    if (not isinstance(environment, dict) or not isinstance(observed, dict) or observed.get('device') != 'CPU' or observed.get('ranks') != [0]
            or observed.get('layout') != 'single-process' or not environment.get('report_ref')
            or not isinstance(layout, dict) or layout.get('kind') != 'cpu-single-process'):
        raise ValueError('unsupported: original baseline has no applicable actual CPU environment/workload evidence; managed GPU guard is unavailable')
    proof = {'kind': 'training-cpu-applicability', 'baseline_reference_sha256': baseline.get('reference_sha256'),
             'environment': observed, 'environment_report_ref': environment['report_ref'], 'layout': layout}
    if observations is not None:
        proof['source_observations'] = _cpu_observations(observations)
    if screen is not None:
        result = screen.get('source_report', screen.get('result', screen)) if isinstance(screen, dict) else None
        scope = result.get('workload', {}).get('scope') if isinstance(result, dict) else None
        actual = scope.get('environment') if isinstance(scope, dict) else None
        if (not isinstance(scope, dict) or scope.get('device') != 'CPU' or not isinstance(actual, dict)
                or actual.get('device') != 'CPU' or actual.get('ranks') != [0] or actual.get('layout') != 'single-process'):
            raise ValueError('unsupported: actual screen has no applicable CPU environment/workload evidence')
        proof['screen_environment'] = actual
    return {**proof, 'sha256': observation_sha256(proof)}


def _cpu_window_contract(proof, request):
    contract = request['execution'].get('cpu_contract')
    if (contract is None or proof.get('contract_sha256') != contract['sha256']
            or proof.get('preparation') != request.get('cpu_contract_preparation')):
        raise ValueError('Core CPU window differs from its original typed contract/acceptance')


def validate_trial_diagnostics(bundle, policy):
    """D continuation requires complete actual readback or explicit optional absence."""
    from ergora.training.materials import observation_sha256, validate_profile_policy

    validate_profile_policy(policy)
    if bundle is None or not isinstance(bundle, dict) or not isinstance(bundle.get('receipt'), dict):
        raise ValueError('blocked: diagnostic receipt is missing or unknown')
    receipt = bundle['receipt']
    if receipt.get('policy') != policy or receipt.get('policy_sha256') != observation_sha256(policy):
        raise ValueError('blocked: diagnostic policy differs from the original selection')
    if receipt.get('status') == 'failed' or receipt.get('status') not in ('complete', 'unavailable', 'not_run'):
        raise ValueError('blocked: diagnostic capture/readback failed or remains unknown')
    if receipt['status'] != 'complete' and (policy['required'] or not receipt.get('reason')):
        raise ValueError('blocked: required diagnostic was not captured and read back')
    if receipt['status'] == 'complete' and (receipt.get('readback') != 'complete' or not bundle.get('raw') or not bundle.get('derived')):
        raise ValueError('blocked: diagnostic capture/readback is incomplete')
    return {'profile_sha256': bundle['receipt_ref']['sha256'], 'policy_sha256': observation_sha256(policy),
            'status': receipt['status'], 'required_satisfied': receipt['status'] == 'complete', 'gaps': bundle['gaps']}


def build_analysis_packet(*, baseline, screen, source_materials, policy):
    """Freeze complete existing evidence for the fixed readonly analyst opportunity."""
    from ergora.training.materials import observation_bytes

    if not isinstance(baseline, dict) or not isinstance(baseline.get('reference'), dict):
        raise ValueError('Analysis packet requires the complete fixed baseline reference')
    if not isinstance(source_materials, dict) or not source_materials:
        raise ValueError('Analysis packet requires complete original source graph/materials')
    baseline_validation = validate_trial_diagnostics(baseline.get('diagnostics'), policy)
    diagnostics = baseline.get('diagnostics') if screen is None else screen.get('diagnostics')
    validation = baseline_validation if screen is None else validate_trial_diagnostics(diagnostics, policy)
    def plain(bundle):
        return {key: value for key, value in bundle.items() if key != 'inventory'}
    packet = {'schema_version': 1, 'kind': 'training-round-analysis-packet', 'policy': policy,
              'baseline_reference': {key: value for key, value in baseline.items() if key not in ('inventory', 'diagnostics')},
              'unprofiled_screen': None if screen is None else {key: value for key, value in screen.items() if key not in ('inventory', 'diagnostics', 'raw')},
              'profile': plain(diagnostics), 'baseline_profile': None if screen is None else plain(baseline['diagnostics']),
              'source_materials': source_materials, 'gaps': baseline_validation['gaps'] + ([] if screen is None else validation['gaps'])}
    raw = observation_bytes(packet, 10_000_000)
    return {'packet': decode_record(raw), 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}


def _reason(code, field, expected=None, observed=None, source_ref=None):
    return {'code': code, 'field': field, 'expected': expected, 'observed': observed, 'source_ref': source_ref}


def _artifact_refs(value, artifacts):
    """Every explicit receipt reference must resolve to the original complete index."""
    if isinstance(value, dict):
        if 'path' in value and ('sha256' in value or 'bytes' in value):
            if set(value) != {'path', 'sha256', 'bytes'}:
                raise ValueError('Baseline receipt requires exact artifact reference identities')
            if artifacts.get(value['path']) != value:
                raise ValueError('Baseline receipt references an unindexed or mismatched artifact')
        else:
            for child in value.values():
                _artifact_refs(child, artifacts)
    elif isinstance(value, list):
        for child in value:
            _artifact_refs(child, artifacts)


def _screen_artifact_index(result):
    """Index the bounded artifact declarations in a selected screen report."""
    indexed = {}
    if not isinstance(result['artifacts'], list) or not 0 < len(result['artifacts']) <= 256:
        raise ValueError('capacity_exceeded: screen artifact index')
    for item in result['artifacts']:
        protocol._exact(item, ('path', 'sha256', 'bytes'), 'Screen artifact')
        if item['path'] == 'screen-result.json' or item['path'] in indexed or type(item['bytes']) is not int or not 0 <= item['bytes'] <= 16 * 1_048_576:
            raise ValueError('Screen artifact index is duplicate, recursive or exceeds capacity')
        indexed[item['path']] = item
    return indexed


def read_cpu_preparation_admission(root, ident, manifest, runner):
    """Read original fixed I/A, without application State, SDK or live observation."""
    import re

    import ergora.training.materials as materials
    if materials.cpu_contract(manifest) is None:
        return None
    if not isinstance(ident, str) or re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,79}', ident) is None:
        raise ValueError('CPU admission requires its original experiment ID')
    if manifest.get('experiment_id') != ident:
        raise ValueError('CPU original admission path differs from its experiment binding')
    root, inventory = Path(root), _Inventory()
    prefix = 'ergora/training-preparations/' + ident
    intent_raw = inventory.read(root, prefix + '.intent.json', 'cpu-preparation', limit=16 * 1_048_576)
    admission_raw = inventory.read(root, prefix + '.cpu-contract-admission.json', 'cpu-preparation', limit=1_048_576)
    manifest_raw = inventory.read(root, 'training/manifests/' + ident + '.json', 'cpu-preparation', limit=16 * 1_048_576)
    if decode_record(manifest_raw) != manifest:
        raise ValueError('CPU preparation manifest changed from its original observation')
    intent, admission = decode_record(intent_raw), decode_record(admission_raw)
    contract = materials.validate_cpu_preparation_admission(admission, intent, manifest_raw, runner)
    assert contract is not None
    original_body = materials.preparation_preview_body(intent)
    if original_body['execution'].get('state_directory') != str(root):
        raise ValueError('CPU original preparation execution root differs from native storage')
    checked = materials.validate_preparation_intent(intent)
    for name, original in ((prefix + '.intent.json', intent_raw),
                           (prefix + '.cpu-contract-admission.json', admission_raw),
                           ('training/manifests/' + ident + '.json', manifest_raw)):
        materials.confirm_file(root / name, original, root)
    inventory.confirm()
    return {'contract': contract, 'contract_sha256': contract['sha256'], 'intent': intent, 'intent_raw': intent_raw,
            'admission': admission, 'admission_raw': admission_raw,
            'preview_sha256': checked['preview_sha256'], 'intent_sha256': checked['intent_sha256']}
