"""CPU execution contract evidence, reuse identity, and cProfile capture verification."""

import hashlib
from pathlib import Path

from ergora.storage.assets import decode_record
from ergora.training.materials import profile_selection, read_profile_capture

from .common import (
    _PROFILE_RECEIPT_FIELDS,
    _cpu_window_contract,
    _Inventory,
    resolve,
)


def cpu_contract_evidence(output, request, manifest, *, inventory=None, require_complete=False, expected_owner=None):
    """Original C/A and locally owned lineage, with no following archived host refs."""
    import ergora.training.execution_protocol as protocol
    import ergora.training.materials as materials
    contract = materials.cpu_contract(manifest)
    if contract is None:
        return None
    output = Path(output)
    inventory = _Inventory() if inventory is None else inventory
    def raw(name, limit=16 * 1_048_576):
        return inventory.read(output, name, 'cpu-materials', limit=limit)
    intent_raw, admission_raw = raw('cpu-contract-preparation-intent.json'), raw('cpu-contract-admission.json')
    intent, admission = decode_record(intent_raw), decode_record(admission_raw)
    body = materials.preparation_preview_body(intent)
    runner = body['sources']['runner']['document']
    manifest_raw = body['files']['training/manifests/' + manifest['experiment_id'] + '.json'].encode('utf-8')
    if decode_record(manifest_raw) != manifest or hashlib.sha256(manifest_raw).hexdigest() != request['binding']['manifest_sha']:
        raise ValueError('Original CPU material manifest differs from its admitted native binding')
    materials.validate_cpu_preparation_admission(admission, intent, manifest_raw, runner)
    if body['execution'] != request['context']['intent']['execution']:
        raise ValueError('Archived CPU preparation execution differs from original managed source')
    checked = materials.validate_preparation_intent(intent)
    envelope = materials.cpu_preparation_observation({'contract': contract, 'contract_sha256': contract['sha256'],
        'intent_raw': intent_raw, 'admission_raw': admission_raw,
        'preview_sha256': checked['preview_sha256'], 'intent_sha256': checked['intent_sha256']}, manifest['experiment_id'], output=True)
    assert envelope is not None
    if request.get('cpu_contract_preparation') != {key: envelope[key] for key in ('intent_ref', 'admission_ref')}:
        raise ValueError('CPU execution request lost its original complete acceptance material')
    metadata = decode_record(raw('cpu-execution-materials.json'))
    materials._exact(metadata, ('schema_version', 'kind', 'contract_sha256', 'budget_context', 'sources',
        'native_ref', 'native_parent_ref', 'managed_records', 'process_records', 'lineage_reason'), 'Original CPU execution material inventory')
    if metadata['schema_version'] != 1 or metadata['kind'] != 'training-cpu-execution-materials' or metadata['contract_sha256'] != contract['sha256']:
        raise ValueError('CPU execution materials differ from their original contract')
    indexed = {}
    for item in metadata['sources']:
        materials._exact(item, ('original_path', 'original_sha256', 'original_bytes', 'artifact_ref'), 'Original archived CPU context source')
        ref = item['artifact_ref']
        original = inventory.read(output, ref['path'], 'cpu-materials', ref['sha256'], 10 * 1_048_576)
        if len(original) != ref['bytes'] or len(original) != item['original_bytes'] or hashlib.sha256(original).hexdigest() != item['original_sha256']:
            raise ValueError('Archived CPU context source differs from its complete original raw reference')
        key = (item['original_path'], item['original_sha256'], item['original_bytes'])
        if key in indexed:
            raise ValueError('Archived CPU source inventory is ambiguous')
        indexed[key] = original
    def archived(ref):
        original = indexed.get((ref['path'], ref['sha256'], ref['bytes']))
        if original is None:
            raise ValueError('CPU context refers outside its complete archived source inventory')
        return decode_record(original)
    context = request['context']
    if context.get('cpu_context') != metadata['budget_context']:
        raise ValueError('Archived CPU budget context differs from its original managed context')
    budget_stable = protocol.validate_cpu_budget_context(context, expected_budget=expected_owner,
        require_complete=require_complete, reader=archived)
    binding = {'intent_sha256': materials.observation_sha256(context['intent']),
               'authorization_sha256': context['authorization']['sha256']}
    def artifact(ref):
        original = inventory.read(output, ref['path'], 'cpu-materials', ref['sha256'], 10 * 1_048_576)
        if len(original) != ref['bytes']:
            raise ValueError('CPU lineage artifact length changed')
        return decode_record(original)
    native = artifact(metadata['native_ref'])
    relation = artifact(metadata['native_parent_ref'])
    materials._exact(metadata['managed_records'], ('request', 'launch', 'attempt', 'ack'), 'Original CPU managed record references')
    managed = {name: artifact(metadata['managed_records'][name]) for name in ('request', 'launch', 'attempt', 'ack')}
    if any(materials.observation_sha256(record) != request['managed'][name + '_sha256'] for name, record in managed.items()):
        raise ValueError('CPU native material differs from its original normal managed record binding')
    if (managed['attempt']['request_sha256'] != request['managed']['request_sha256']
            or managed['attempt']['launch_sha256'] != request['managed']['launch_sha256']
            or managed['ack']['attempt_sha256'] != request['managed']['attempt_sha256']
            or managed['ack']['executor'] != managed['attempt']['executor']):
        raise ValueError('CPU native material lost its original normal managed attempt/ack chain')
    native_stable = materials.validate_cpu_context_observation(native, contract=contract, role='native', binding=binding,
        expected_subject=managed['attempt']['executor'], require_complete=require_complete)
    materials._exact(relation, ('kind', 'binding', 'supervisor', 'supervisor_parent_pid', 'budget'), 'Original CPU native parent relation')
    if (relation['kind'] != 'training-cpu-native-parent' or relation['binding'] != binding
            or relation['supervisor'] != managed['attempt']['supervisor']
            or native['subject']['parent_pid'] != relation['supervisor']['pid']
            or relation['supervisor_parent_pid'] != relation['budget']['pid']):
        raise ValueError('CPU native context lost its actual original supervisor/budget relationship')
    if require_complete and budget_stable != native_stable:
        raise ValueError('unsupported: original CPU placement changed from budget to native executor')
    if expected_owner is not None:
        expected = dict(expected_owner)
        if str(expected.get('start_ticks')) != str(relation['budget']['start_ticks']) or any(expected.get(key) != relation['budget'][key] for key in ('pid', 'boot_id')):
            raise ValueError('CPU native parent differs from its original normal managed owner')
    wrapped = []
    for name in ('cpu-wrapper-context.json', 'cpu-wrapper-prepared-context.json'):
        frame = decode_record(raw(name, 10 * 1_048_576))
        wrapped.append((frame, materials.validate_cpu_context_observation(frame, contract=contract, role='wrapper',
            binding=binding, require_complete=require_complete)))
    if any(item[0]['subject'] != wrapped[0][0]['subject'] for item in wrapped[1:]):
        raise ValueError('Source construction changed its original wrapper/thread subject')
    if metadata['process_records'] is None:
        if not isinstance(metadata['lineage_reason'], str) or not metadata['lineage_reason']:
            raise ValueError('Unavailable CPU process lineage requires its actual reason')
        if require_complete:
            raise ValueError(metadata['lineage_reason'])
    else:
        if metadata['lineage_reason'] is not None:
            raise ValueError('Complete CPU lineage cannot also claim unavailability')
        original_request_raw = raw('cpu-contract-configuration-request.json')
        original_request = decode_record(original_request_raw)
        if (original_request != {key: value for key, value in request.items() if key != '_raw_sha256'}
                or ('_raw_sha256' in request and hashlib.sha256(original_request_raw).hexdigest() != request['_raw_sha256'])):
            raise ValueError('Archived CPU configuration request differs from its original complete binding')
        core = decode_record(raw('cpu-core-sources.json'))
        materials._exact(core, ('package_directory', 'sources', 'contract_sha256'), 'Original archived CPU core source map')
        package = Path(core['package_directory'])
        state = Path(body['execution']['state_directory'])
        if (not package.is_absolute() or str(package) != core['package_directory'] or package.name != 'ergora'
                or not state.is_absolute() or str(state) != body['execution']['state_directory']
                or core['contract_sha256'] != contract['sha256']
                or materials.observation_sha256(core['sources']) != contract['implementation']['core_sources_sha256']
                or request['cpu_contract_core'] != {'package_directory': str(package),
                    'sources_sha256': contract['implementation']['core_sources_sha256']}
                or 'training/configuration.py' not in core['sources']):
            raise ValueError('Archived CPU command lacks its original admitted core source map')
        job = state / 'training/jobs' / manifest['experiment_id']
        expected_command = [runner['command'][0], str(package / 'training/configuration.py'), str(job / 'configuration-request.json')]
        records = {name: artifact(metadata['process_records'][name]) for name in ('request', 'started', 'pid')}
        process = decode_record(raw('cpu-process-context.json', 10 * 1_048_576))
        process_stable = materials.validate_cpu_context_observation(process, contract=contract, role='process', binding=binding,
            expected_subject={'pid': records['started']['monitor_pid']}, require_complete=require_complete)
        if (process['subject']['parent_pid'] != native['subject']['pid']
                or wrapped[0][0]['subject']['parent_pid'] != records['pid']['pid']
                or records['request']['output'] != request['output']
                or request['output'] != str(job / 'run-output')
                or records['request']['command'] != expected_command or records['started']['command'] != expected_command):
            raise ValueError('CPU source wrapper lost its actual fixed process_job/timeout/native relation')
        if require_complete and any(value != native_stable for value in (process_stable, *[item[1] for item in wrapped])):
            raise ValueError('unsupported: original CPU placement changed across its owned native/source handoff')
    inventory.confirm()
    return envelope


def cpu_reuse_identity(baseline, screen):
    """Read independently bound original physical/placement facts for negative reuse."""
    from ergora.training.materials import validate_cpu_window_identity

    reference = baseline.get('reference') if isinstance(baseline, dict) else None
    receipt = reference.get('receipt') if isinstance(reference, dict) else None
    result = screen.get('result') if isinstance(screen, dict) else None
    if not isinstance(receipt, dict) or not isinstance(result, dict):
        raise ValueError('unsupported: CPU reuse lacks original baseline/screen evidence')
    original_contract = baseline.get('cpu_contract')
    screen_contract = screen.get('cpu_contract')
    if (not isinstance(original_contract, dict) or not isinstance(screen_contract, dict)
            or original_contract['contract_sha256'] != screen_contract['contract_sha256']):
        raise ValueError('unsupported: original baseline/screen lacks its original typed CPU contract/acceptance')
    if baseline.get('cpu_owner') is None or screen.get('cpu_owner') is None:
        raise ValueError('unsupported: original CPU material lacks its normal managed owner')
    for observed in (baseline, screen):
        source = observed['cpu_materials']
        resolve('cpu_contract_evidence', cpu_contract_evidence)(Path(source['output']), source['request'], source['manifest'], require_complete=True,
                              expected_owner=observed['cpu_owner'])
    measurements = receipt.get('measurement', [])
    windows = result.get('windows', [])
    if not measurements or not windows:
        raise ValueError('unsupported: CPU reuse lacks original unprofiled windows')
    subjects = [(receipt, receipt['baseline'].get('core_cpu_execution'), 'baseline',
        [item['provenance'] for item in measurements]),
        (result, result['workload']['scope'].get('core_cpu_execution'), 'screen',
         [item['provenance'] for item in windows])]
    from ergora.training.materials import read_raw
    def original_core(proof, observed):
        if not isinstance(proof, dict):
            raise ValueError('unsupported: original core-owned CPU window proof is missing')
        envelope = observed['cpu_contract']
        if (proof.get('contract_sha256') != envelope['contract_sha256']
                or proof.get('preparation') != {key: envelope[key] for key in ('intent_ref', 'admission_ref')}):
            raise ValueError('Original CPU window lost its typed contract/acceptance binding')
        wrapper = decode_record(read_raw(Path(observed['cpu_materials']['output']) / 'cpu-wrapper-prepared-context.json', 10 * 1_048_576))
        for snapshot in (proof.get('before'), proof.get('after')):
            raw = snapshot.get('raw') if isinstance(snapshot, dict) else None
            provenance = raw.get('allocation_provenance') if isinstance(raw, dict) else None
            actual_subject = provenance.get('subject') if isinstance(provenance, dict) else None
            if not isinstance(actual_subject, dict):
                raise ValueError('unsupported: original core-owned CPU window subject proof is unavailable')
            if any(actual_subject.get(key) != value for key, value in wrapper['subject'].items()):
                raise ValueError('Original CPU measured thread is not its actual admitted wrapper subject')
    identities = []
    unprofiled_ids = {item[key] for _, _, _, values in subjects for item in values for key in ('run_id', 'window_id')}
    for owner, proof, phase, provenance in subjects:
        observed_material = baseline if phase == 'baseline' else screen
        original_core(proof, observed_material)
        execution_phases = {item['execution_phase_id'] for item in provenance}
        if len(execution_phases) != 1:
            raise ValueError('CPU reuse changed its original unprofiled execution phase')
        selected = [{key: item[key] for key in ('run_id', 'window_id')} for item in provenance]
        unprofiled_ids.update(value for item in selected for value in item.values())
        identities.append(validate_cpu_window_identity(proof, binding=owner['binding'],
            native_request_sha256=owner['native_request_sha256'], managed=owner['managed'], source=owner['source'],
            execution_phase_id=next(iter(execution_phases)), phase=phase, operation='unprofiled', windows=selected))
        diagnostics = baseline.get('diagnostics') if phase == 'baseline' else screen.get('diagnostics')
        if not isinstance(diagnostics, dict) or diagnostics.get('status') != 'complete' or not diagnostics.get('raw'):
            raise ValueError('unsupported: CPU reuse requires the original actual profile hardware/window proof')
        for entry in diagnostics['raw']:
            capture = entry['capture']
            actual, selection = capture['actual'], capture['selection']
            if selection['phase'] != phase or any(selection[key] in unprofiled_ids for key in ('run_id', 'window_id')):
                raise ValueError('CPU reuse mixes original profile and unprofiled windows')
            if (any(capture[key] != owner[key] for key in ('binding', 'managed'))
                    or {key: value for key, value in capture['source'].items() if key != 'repo'}
                       != {key: value for key, value in owner['source'].items() if key != 'repo'}):
                raise ValueError('CPU profile hardware observation changed its original binding')
            original_core(actual['hardware'].get('core_cpu_execution'), observed_material)
            identities.append(validate_cpu_window_identity(actual['hardware'].get('core_cpu_execution'),
                binding=owner['binding'], native_request_sha256=owner['native_request_sha256'],
                managed=owner['managed'], source=owner['source'], execution_phase_id=next(iter(execution_phases)),
                phase=phase, operation='profiled', windows=[{key: selection[key] for key in ('run_id', 'window_id')}]))
    if any(identity != identities[0] for identity in identities[1:]):
        raise ValueError('unsupported: original baseline/screen/profile CPU hardware or placement differs')
    return identities[0]


def _checked_profile_capture(raw, receipt, selection, policy, request):
    from ergora.training.materials import _exact, validate_cpu_window_identity

    capture, text = read_profile_capture(raw)
    for key in ('source', 'binding', 'managed', 'configuration_request_sha256'):
        if capture[key] != receipt[key]:
            raise ValueError('Profile raw capture differs from its managed receipt')
    actual = capture['actual']
    _exact(actual, ('phase', 'rank', 'window_id', 'run_id', 'window', 'input_identity', 'hardware',
                    'work_completed', 'warmup_work_completed', 'measurement_mode'), 'Source profile observation')
    if (capture['selection'] != selection or any(actual[key] != selection[key] for key in ('phase', 'rank', 'window_id', 'run_id', 'window'))
            or type(actual['rank']) is not int or actual['measurement_mode'] != 'profiled' or not isinstance(actual['input_identity'], dict) or not actual['input_identity']
            or not isinstance(actual['hardware'], dict)
            or {key: actual['hardware'].get(key) for key in ('device', 'ranks', 'layout')} != {'device': 'CPU', 'ranks': [0], 'layout': 'single-process'}
            or type(actual['work_completed']) is not int or type(actual['warmup_work_completed']) is not int
            or actual['work_completed'] != policy['window']['work'] or actual['warmup_work_completed'] != policy['window']['warmup_work']):
        raise ValueError('Profile raw source observation differs from its separate actual window')
    hardware = actual['hardware']
    _exact(hardware, ('device', 'ranks', 'layout', *(['cpu_execution'] if 'cpu_execution' in hardware else []),
                      *(['core_cpu_execution'] if 'core_cpu_execution' in hardware else [])), 'Profile CPU hardware observation')
    for key in ('cpu_execution', 'core_cpu_execution'):
        if key in hardware:
            proof = hardware[key]
            if request is not None and key == 'core_cpu_execution':
                _cpu_window_contract(proof, request)
            validate_cpu_window_identity(proof, binding=receipt['binding'],
                native_request_sha256=request['native_request_sha256'] if request is not None else proof['native_request_sha256'],
                managed=receipt['managed'], source=receipt['source'],
                execution_phase_id=request['execution_phase_id'] if request is not None else proof['execution_phase_id'],
                phase=receipt['phase'], operation='profiled',
                windows=[{field: selection[field] for field in ('run_id', 'window_id')}], require_complete=False)
    return capture, text


def _profile_contents(output, policy, *, request=None, inventory=None, receipt_raw=None):
    """The collector can validate pending receipt bytes before immutable publication."""
    from ergora.training.materials import _exact, observation_sha256, validate_profile_policy

    validate_profile_policy(policy)
    output = Path(output)
    inventory = _Inventory() if inventory is None else inventory
    if receipt_raw is None:
        receipt_raw = inventory.read(output, 'profile-receipt.json', 'profile')
    receipt = decode_record(receipt_raw)
    _exact(receipt, _PROFILE_RECEIPT_FIELDS, 'Profile receipt')
    if (type(receipt['schema_version']) is not int or receipt['schema_version'] != 1 or receipt['kind'] != 'training-profile-receipt'
            or receipt['policy'] != policy or receipt['policy_sha256'] != observation_sha256(policy)
            or receipt['tool'] != policy['tool'] or receipt['reader'] != policy['reader']
            or receipt['source_operation'] != policy['source_operation']
            or receipt['phase'] not in policy['phases']):
        raise ValueError('Profile receipt differs from the frozen diagnostic policy')
    if request is not None:
        for key, expected in {'binding': request['binding'], 'managed': request['managed'],
                'source': request['configuration_readback']['source'],
                'configuration_request_sha256': request['_raw_sha256'],
                'phase': 'screen' if request['execution']['operation'] == 'training-screen' else 'baseline'}.items():
            if receipt[key] != expected:
                raise ValueError('Profile receipt differs from its original managed ' + key)
    if (receipt['status'] not in ('complete', 'unavailable', 'not_run', 'failed')
            or not isinstance(receipt['captures'], list) or not isinstance(receipt['attempts'], list)):
        raise ValueError('Profile receipt has unknown capture actuality')
    maximum = policy['captures'] * len(policy['ranks'])
    if len(receipt['captures']) > maximum or len(receipt['attempts']) > maximum:
        raise ValueError('Profile receipt exceeds its frozen opportunity count')
    attempts = set()
    for attempt in receipt['attempts']:
        _exact(attempt, ('selection', 'capture', 'readback', 'reason'), 'Profile attempt')
        selected = attempt['selection']
        if (not isinstance(selected, dict) or type(selected.get('rank')) is not int
                or type(selected.get('capture_index')) is not int):
            raise ValueError('Profile attempt lacks its original typed selection')
        key = (selected['rank'], selected['capture_index'])
        if key in attempts or selected['rank'] not in policy['ranks'] or type(selected['capture_index']) is not int or not 0 <= selected['capture_index'] < policy['captures']:
            raise ValueError('Profile receipt repeats or changes an attempted opportunity')
        attempts.add(key)
        if attempt['capture'] not in ('complete', 'failed') or attempt['readback'] not in ('complete', 'not_run', 'failed'):
            raise ValueError('Profile attempt remains unknown')
    if receipt['status'] == 'complete':
        if (receipt['reason'] is not None or receipt['readback'] != 'complete' or len(receipt['captures']) != maximum
                or len(receipt['attempts']) != maximum or any(item['capture'] != 'complete' or item['readback'] != 'complete' or item['reason'] is not None for item in receipt['attempts'])):
            raise ValueError('Profile capture/readback is incomplete')
    elif not isinstance(receipt['reason'], str) or not receipt['reason']:
        raise ValueError('Unavailable/failed profile requires its actual reason')
    if receipt['status'] in ('unavailable', 'not_run'):
        if receipt['captures'] or receipt['attempts'] or receipt['readback'] != 'not_run' or receipt['raw_bytes'] != 0 or receipt['derived_bytes'] != 0:
            raise ValueError('Unavailable profile cannot claim a capture/readback opportunity')
        for rank in policy['ranks']:
            for ordinal in range(policy['captures']):
                for suffix in ('.json', '.txt'):
                    if inventory.read(output, f"profile/{receipt['phase']}-{rank}-{ordinal}{suffix}",
                            'profile', optional=True) is not None:
                        raise ValueError('Unavailable diagnostic already has an original capture opportunity')
    elif receipt['status'] == 'failed' and receipt['readback'] not in ('failed', 'not_run'):
        raise ValueError('Failed diagnostic cannot claim complete readback')
    raw_items, derived_items = [], []
    if receipt['captures']:
        if policy['tool'] != 'cprofile-json' or policy['reader'] != 'cprofile-json' or policy['source_operation'] != 'cpu-diagnostic' or policy['ranks'] != [0]:
            raise ValueError('Profile receipt claims an unsupported actual operation')
        raw_items, derived_items, total_raw, total_derived, elapsed, selections = [], [], 0, 0, 0, set()
        for item in receipt['captures']:
            _exact(item, ('raw_ref', 'derived_ref', 'selection'), 'Profile capture index')
            selection = item['selection']
            _exact(selection, ('phase', 'rank', 'capture_index', 'window_id', 'run_id', 'window', 'source_operation'), 'Profile selection')
            ordinal = selection['capture_index']
            if (selection['phase'] != receipt['phase'] or type(selection['rank']) is not int or selection['rank'] not in policy['ranks']
                    or type(ordinal) is not int or not 0 <= ordinal < policy['captures']
                    or selection['window'] != policy['window'] or selection['source_operation'] != policy['source_operation']
                    or (selection['rank'], ordinal) in selections):
                raise ValueError('Profile capture selection differs from its frozen rank/window/count')
            selections.add((selection['rank'], ordinal))
            if not any(attempt['selection'] == selection and attempt['capture'] == 'complete' for attempt in receipt['attempts']):
                raise ValueError('Profile raw capture lacks its original durable opportunity')
            if selection != profile_selection(receipt['configuration_request_sha256'], receipt['phase'], policy, ordinal):
                raise ValueError('Profile IDs differ from the original separate diagnostic window')
            for key, suffix in (('raw_ref', '.json'), ('derived_ref', '.txt')):
                ref = item[key]
                _exact(ref, ('path', 'sha256', 'bytes'), 'Profile raw reference')
                expected_path = f"profile/{receipt['phase']}-{selection['rank']}-{ordinal}{suffix}"
                if ref['path'] != expected_path or type(ref['bytes']) is not int or ref['bytes'] < 0:
                    raise ValueError('Profile reference differs from its fixed original capture path')
            raw = inventory.read(output, item['raw_ref']['path'], 'profile', item['raw_ref']['sha256'], policy['max_raw_bytes'])
            derived = inventory.read(output, item['derived_ref']['path'], 'profile', item['derived_ref']['sha256'], policy['max_derived_bytes'])
            if len(raw) != item['raw_ref']['bytes'] or len(derived) != item['derived_ref']['bytes']:
                raise ValueError('Profile original raw/derived bytes differ from their complete receipt')
            capture, text = _checked_profile_capture(raw, receipt, selection, policy, request)
            if derived != text.encode('utf-8'):
                raise ValueError('Profile fixed-reader readback differs from exact derived text')
            total_raw += len(raw)
            total_derived += len(derived)
            elapsed += capture['elapsed_seconds']
            raw_items.append({'ref': item['raw_ref'], 'capture': capture})
            derived_items.append({'ref': item['derived_ref'], 'text': text})
        if (total_raw != receipt['raw_bytes'] or total_derived != receipt['derived_bytes']
                or total_raw > policy['max_raw_bytes'] or total_derived > policy['max_derived_bytes']
                or (receipt['status'] == 'complete' and elapsed > policy['maximum_seconds'])):
            raise ValueError('capacity_exceeded: complete profile raw/derived evidence')
    if not receipt['captures'] and (receipt['raw_bytes'] != 0 or receipt['derived_bytes'] != 0):
        raise ValueError('Profile receipt claims bytes without original captured files')
    inventory.confirm()
    return {'receipt': receipt, 'receipt_ref': {'path': 'profile-receipt.json', 'sha256': hashlib.sha256(receipt_raw).hexdigest(), 'bytes': len(receipt_raw)},
            'raw': raw_items, 'derived': derived_items, 'status': receipt['status'],
            'required_satisfied': receipt['status'] == 'complete',
            'gaps': [] if receipt['status'] == 'complete' else [{'code': receipt['status'], 'reason': receipt['reason']}], 'inventory': inventory}


def profile_bundle(output, policy, *, request=None, inventory=None):
    """Authenticate the original durable receipt and exact finite raw/derived files."""
    return _profile_contents(output, policy, request=request, inventory=inventory)
