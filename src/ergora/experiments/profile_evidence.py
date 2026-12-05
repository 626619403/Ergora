"""CPU execution contract evidence, reuse identity, and cProfile capture verification."""

import hashlib
from pathlib import Path

from ergora.experiments.cprofile import checked_capture, verify_independent_window, verify_profile_bundle
from ergora.experiments.inventory import _cpu_window_contract, _Inventory
from ergora.storage.assets import decode_record


def cpu_contract_evidence(output, request, manifest, *, inventory=None, require_complete=False, expected_owner=None):
    """Original C/A and locally owned lineage, with no following archived host refs."""
    import ergora.experiments.execution_records as protocol
    import ergora.experiments.materials as materials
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
                or 'experiments/configuration.py' not in core['sources']):
            raise ValueError('Archived CPU command lacks its original admitted core source map')
        job = state / 'training/jobs' / manifest['experiment_id']
        expected_command = [runner['command'][0], str(package / 'experiments/configuration.py'), str(job / 'configuration-request.json')]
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
    from ergora.experiments.materials import validate_cpu_window_identity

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
        cpu_contract_evidence(Path(source['output']), source['request'], source['manifest'], require_complete=True,
                              expected_owner=observed['cpu_owner'])
    measurements = receipt.get('measurement', [])
    windows = result.get('windows', [])
    if not measurements or not windows:
        raise ValueError('unsupported: CPU reuse lacks original unprofiled windows')
    subjects = [(receipt, receipt['baseline'].get('core_cpu_execution'), 'baseline',
        [item['provenance'] for item in measurements]),
        (result, result['workload']['scope'].get('core_cpu_execution'), 'screen',
         [item['provenance'] for item in windows])]
    from ergora.experiments.materials import read_raw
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
            verify_independent_window(capture, owner, phase, unprofiled_ids)
            original_core(actual['hardware'].get('core_cpu_execution'), observed_material)
            identities.append(validate_cpu_window_identity(actual['hardware'].get('core_cpu_execution'),
                binding=owner['binding'], native_request_sha256=owner['native_request_sha256'],
                managed=owner['managed'], source=owner['source'], execution_phase_id=next(iter(execution_phases)),
                phase=phase, operation='profiled', windows=[{key: selection[key] for key in ('run_id', 'window_id')}]))
    if any(identity != identities[0] for identity in identities[1:]):
        raise ValueError('unsupported: original baseline/screen/profile CPU hardware or placement differs')
    return identities[0]


def _checked_profile_capture(raw, receipt, selection, policy, request):
    from ergora.experiments.materials import validate_cpu_window_identity

    capture, text = checked_capture(raw, receipt, selection, policy)
    hardware = capture['actual']['hardware']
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
    return verify_profile_bundle(Path(output), policy, _Inventory() if inventory is None else inventory,
                                 _checked_profile_capture, request=request, receipt_raw=receipt_raw)


def profile_bundle(output, policy, *, request=None, inventory=None):
    """Authenticate the original durable receipt and exact finite raw/derived files."""
    return _profile_contents(output, policy, request=request, inventory=inventory)
