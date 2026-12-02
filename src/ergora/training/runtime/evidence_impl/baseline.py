"""Accepted archive validation and baseline-reference evidence assembly."""

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Literal, overload

import ergora.training.execution_protocol as protocol
from ergora.storage.assets import decode_record

from .common import (
    _artifact_refs,
    _cpu_window_contract,
    _Inventory,
    _reason,
    resolve,
)
from .profiles import cpu_contract_evidence, profile_bundle


def _accepted_archive(project, ident, binding, baseline_id, gate, read, *, max_artifacts=None):
    """Verify original accepted metadata for the diagnostic and full-inventory readers."""
    import perfctl

    evidence_sha = gate['evidence_sha256']
    perfctl.sha(evidence_sha, 'evidence_sha256')
    prefix = f'training/projects/{project.project["id"]}/perf/experiments/{ident}/accepted-evidence/{evidence_sha}/'
    archive = project.adapter.safe_file(project.root, prefix[:-1])

    def document(name):
        raw = read(prefix + name)
        value = decode_record(raw)
        return value, hashlib.sha256(raw).hexdigest()

    archive_gate, _ = document('gate-result.json')
    if project.sha(gate['archive_report']) != project.sha({**archive_gate, 'archive_path': str(archive)}):
        raise ValueError('Archived gate differs from the original job gate report')
    expected = {'status': 'ELIGIBLE_FOR_HUMAN_REVIEW', 'experiment_id': ident,
                'baseline_id': baseline_id, 'candidate_commit': binding['candidate_sha'],
                'manifest_sha256': binding['manifest_sha'], 'evidence_sha256': evidence_sha}
    if any(archive_gate.get(key) != value for key, value in expected.items()):
        raise ValueError('Archived gate belongs to another evidence or experiment')
    evidence, evidence_digest = document('evidence.json')
    if evidence_digest != evidence_sha:
        raise ValueError('Archived evidence bytes differ from their original content address')
    expected.pop('status')
    expected.pop('evidence_sha256')
    if (type(evidence.get('schema_version')) is not int or evidence['schema_version'] != 1
            or any(evidence.get(key) != value for key, value in expected.items())):
        raise ValueError('Archived evidence belongs to another manifest or experiment')
    manifest, manifest_digest = document('_archive_meta/manifest.json')
    execution = manifest.get('execution')
    if execution is not None:
        from ergora.training.materials import _exact, validate_profile_policy
        _exact(execution, ('operation', *(['profile'] if 'profile' in execution else []), *(['cpu_contract'] if 'cpu_contract' in execution else [])), 'Archived full execution')
        if 'cpu_contract' in execution:
            from ergora.training.materials import validate_cpu_execution_contract
            validate_cpu_execution_contract(execution['cpu_contract'])
        if execution['operation'] != 'full-verify':
            raise ValueError('Accepted archive requires original full verification')
        if 'profile' in execution:
            validate_profile_policy(execution['profile'])
    if manifest_digest != binding['manifest_sha']:
        raise ValueError('Archived manifest bytes differ from the original binding')
    baseline, baseline_digest = document('_archive_meta/baseline.json')
    if baseline_digest != archive_gate['baseline_snapshot_sha256']:
        raise ValueError('Archived baseline bytes differ from the original gate snapshot')
    perfctl.baseline_ok(manifest, baseline)
    comparator_sha = hashlib.sha256(read(prefix + '_archive_meta/compare_runs.py')).hexdigest()
    if comparator_sha != manifest['comparison_tool_sha256']:
        raise ValueError('Archived comparator differs from the original manifest')
    artifacts = {}
    if not isinstance(evidence.get('artifacts'), list) or not evidence['artifacts']:
        raise ValueError('Archived evidence has no artifact index')
    if max_artifacts is not None and len(evidence['artifacts']) > max_artifacts:
        raise ValueError(f'capacity_exceeded: archived evidence indexes more than {max_artifacts} artifacts')
    for item in evidence['artifacts']:
        name = item['path']
        perfctl.local_file(archive, name)
        project.adapter.safe_file(project.root, prefix + name)
        perfctl.sha(item['sha256'], 'artifact sha256')
        if name in artifacts:
            raise ValueError('Archived evidence has a duplicate artifact path')
        artifacts[name] = item
    return {'evidence_sha256': evidence_sha, 'path': str(archive), 'evidence': evidence,
            'gate_result': archive_gate, 'manifest': manifest, 'baseline': baseline,
            'comparator_sha256': comparator_sha, 'artifact_content_status': 'not_read'}, artifacts


def _retained_tracking(chain, read, evidence_sha, gate_sha, output_sha):
    path = chain.prefix + '/managed-execution/'
    attempt_raw = read(path + 'tracking-attempt.json', optional=True)
    if attempt_raw is None:
        if chain.requires_tracking_checkpoint():
            raise ValueError('Required original full tracking checkpoint is missing')
        if read(path + 'tracking-outcome.json', optional=True) is not None:
            raise ValueError('Tracking outcome has no original attempt checkpoint')
        return {'status': 'not_recorded'}
    attempt = decode_record(attempt_raw)
    protocol._match(attempt, chain.tracking_checkpoint(evidence_sha, gate_sha, output_sha),
                    'Original tracking checkpoint')
    attempt_sha = hashlib.sha256(attempt_raw).hexdigest()
    result = {'status': 'unknown', 'tracking_attempt_sha256': attempt_sha}
    try:
        outcome_raw = read(path + 'tracking-outcome.json', optional=True)
        if outcome_raw is None:
            return result
        outcome = decode_record(outcome_raw)
        status = outcome.get('status')
        if status not in ('raised', 'returned'):
            raise ValueError('Original tracking outcome has an invalid status')
        key = 'error_type' if status == 'raised' else 'run_id'
        value = outcome.get(key)
        if not isinstance(value, str) or not 1 <= len(value) <= 128:
            raise ValueError('Original tracking outcome has an invalid ' + key)
        protocol._match(outcome, {'schema_version': 1, 'kind': 'training-tracking-outcome',
                        'tracking_attempt_sha256': attempt_sha, 'status': status, key: value},
                        'Original tracking outcome')
    except (OSError, ValueError) as error:
        return {**result, 'status': 'unavailable', 'reason': str(error)}
    return {**result, 'status': status, key: value,
            'tracking_outcome_sha256': hashlib.sha256(outcome_raw).hexdigest()}


def _managed_archive(project, experiment, chain, inventory):
    """Verify the native gate, checkpoint and archived artifact bytes for this attempt."""
    ident, files = experiment['experiment_id'], experiment['files']
    root = project.root
    job = f'training/jobs/{ident}/'
    gate_name, result_name = job + 'gate-report.json', job + 'result.json'

    def read(relative, expected=None, *, optional=False):
        return inventory.read(root, relative, 'archive', expected, evidence=False, optional=optional)

    if chain.records['request']['native_request_sha256'] != files['state/' + job + 'request.json']:
        raise ValueError('Original native request differs from the managed attempt')
    project.registration(inventory)
    for path, raw in chain.originals.items():
        inventory.read(root, path.relative_to(root).as_posix(), 'execution',
                       hashlib.sha256(raw).hexdigest(), 16 * 1_048_576, evidence=False)
    for relative in (job + 'started.json', f'training/manifests/{ident}.json', f'training/specs/{ident}.json',
                     f'training/projects/{project.project["id"]}/perf/experiments/{ident}/manifest.json'):
        read(relative, files['state/' + relative])
    saved_result = read(result_name, files.get('state/' + result_name), optional=True)
    if (saved_result is None) != (experiment['recorded_result_state'] is None):
        raise ValueError('Original native result changed during retained archive observation')
    gate_raw = read(gate_name, files.get('state/' + gate_name))
    gate = decode_record(gate_raw)
    binding = experiment['binding']
    if (gate['passed'] is not True or gate['binding'] != binding
            or gate['manifest_sha256'] != binding['manifest_sha']):
        raise ValueError('No passing local gate matches the original native job')
    archive_output = read(job + 'archive-output/execution.log')
    # The native executor consumes the leading JSON and leaves the trailing log intact.
    archive_report, _ = json.JSONDecoder().raw_decode(archive_output.decode('utf-8').lstrip())
    if project.sha(archive_report) != project.sha(gate['archive_report']):
        raise ValueError('Original native archive output differs from the retained gate report')
    archive, artifacts = _accepted_archive(project, ident, binding, experiment['baseline_id'], gate, read, max_artifacts=256)
    for name, artifact in artifacts.items():
        inventory.read(archive['path'], name, 'archive', artifact['sha256'], 16 * 1_048_576, evidence=False)
    gate_sha = hashlib.sha256(gate_raw).hexdigest()
    output_sha = hashlib.sha256(archive_output).hexdigest()
    tracking = _retained_tracking(chain, read, archive['evidence_sha256'], gate_sha, output_sha)
    return {'gate_report_sha256': gate_sha, 'archive_output_sha256': output_sha, 'tracking': tracking,
            'archive': {**archive, 'artifact_content_status': 'verified'}}, saved_result


def _resource_coverage(resources, artifacts, read_artifact):
    """Classify measured resource data; a soft limit does not replace the full gate."""
    import ergora.training.execution_protocol as protocol

    if not isinstance(resources, list):
        raise ValueError('Resources must list measured metrics or remain empty')
    _artifact_refs(resources, artifacts)
    resource_reasons = []
    resource_invalid = False
    for metric in resources:
        protocol._exact(metric, ('metric', 'unit', 'aggregation', 'scope', 'observed', 'limit', 'report_ref'), 'Baseline resource metric')
        if any(not isinstance(metric[key], str) or not metric[key].strip() for key in ('metric', 'unit', 'aggregation')):
            raise ValueError('Resource metric, unit and aggregation must be nonblank text')
        scope = metric['scope']
        if not ((isinstance(scope, str) and scope.strip()) or (isinstance(scope, dict) and scope)):
            raise ValueError('Resource scope must be nonblank text or a nonempty bounded JSON object')
        if (type(metric['observed']) not in (int, float) or metric['observed'] < 0
                or (type(metric['observed']) is float and not math.isfinite(metric['observed']))):
            raise ValueError('Baseline resource metrics require measured finite nonnegative values with explicit units')
        if metric['limit'] is not None and (type(metric['limit']) not in (int, float) or metric['limit'] < 0
                or (type(metric['limit']) is float and not math.isfinite(metric['limit']))):
            raise ValueError('Baseline resource limits require finite nonnegative values')
        if read_artifact(metric['report_ref']).get('metric') != {key: value for key, value in metric.items() if key != 'report_ref'}:
            raise ValueError('Baseline resource report differs from its receipt')
        if metric['unit'] not in ('bytes', 'seconds', 'samples', 'tokens', 'updates', 'percent'):
            resource_reasons.append(_reason('reader_unsupported', 'resources.' + str(metric['metric']) + '.unit', observed=metric['unit']))
            continue
        # A measured soft-limit violation belongs to this dimension; it does
        # not invalidate the archive or its separate quality/timing evidence.
        if metric['limit'] is not None and metric['observed'] > metric['limit']:
            resource_invalid = True
            resource_reasons.append(_reason('resource_limit_exceeded', 'resources.' + str(metric['metric']) + '.limit',
                                           metric['limit'], metric['observed'], metric['report_ref']))
    return {'state': 'invalid' if resource_invalid else 'observed' if resources and not resource_reasons else 'unavailable',
            'metrics': resources, 'reasons': resource_reasons if resources else [_reason('resource_not_measured', 'resources')]}


def _receipt_coverage(receipt, configuration, configuration_request, manifest, binding, artifacts, read_artifact, chain):
    """Bind source-owned baseline facts to original work; generic checks grant no quality."""
    import ergora.training.execution_protocol as protocol

    reasons = []
    if receipt is None:
        return [_reason('missing_baseline_receipt', 'receipt')], False
    protocol._exact(receipt, ('schema_version', 'kind', 'binding', 'native_request_sha256', 'runner_sha256',
        'managed', 'configuration_receipt_sha256', 'source', 'baseline_observation_sha256',
        'baseline', 'oracle', 'environment', 'measurement', 'resources'), 'Baseline reference receipt')
    if type(receipt['schema_version']) is not int or receipt['schema_version'] != 1 or receipt['kind'] != 'baseline-reference-receipt':
        raise ValueError('Unsupported baseline reference receipt')
    _artifact_refs(receipt, artifacts)
    if configuration is None or configuration_request is None or chain is None or chain.records['ack'] is None:
        return [_reason('missing_baseline_receipt', 'configuration_binding')], False
    expected = {'binding': binding, 'native_request_sha256': configuration_request['native_request_sha256'],
                'runner_sha256': configuration_request['runner_sha256'], 'managed': configuration_request['managed'],
                'configuration_receipt_sha256': artifacts['configuration-receipt.json']['sha256'],
                'source': configuration_request['configuration_readback']['source'],
                'baseline_observation_sha256': chain.sha(configuration['observations']['baseline'])}
    if any(receipt[key] != value for key, value in expected.items()):
        raise ValueError('Baseline reference receipt differs from its original configuration or execution')
    if (configuration['binding'] != binding or configuration['native_request_sha256'] != chain.records['request']['native_request_sha256']
            or configuration['source'] != expected['source'] or configuration['managed'] != expected['managed']
            or expected['managed'] != {name + '_sha256': chain.sha(chain.records[name]) for name in ('request', 'launch', 'attempt', 'ack')}
            or configuration_request['configuration_readback'] != chain.native['runner']['configuration_readback']
            or configuration['runner_sha256'] != chain.sha(chain.native['runner'])
            or configuration['request_sha256'] != hashlib.sha256(chain.originals[chain.folder.parent / 'configuration-request.json']).hexdigest()
            or configuration_request['binding'] != binding
            or chain.sha(configuration_request['context']) != chain.owner['context_sha256']):
        raise ValueError('Baseline configuration receipt is not bound to its original managed execution')
    baseline, oracle, environment = (receipt[key] for key in ('baseline', 'oracle', 'environment'))
    if isinstance(baseline, dict) and 'core_cpu_execution' in baseline:
        _cpu_window_contract(baseline['core_cpu_execution'], configuration_request)
        from ergora.training.materials import validate_cpu_window_identity
        validate_cpu_window_identity(baseline['core_cpu_execution'], binding=binding,
            native_request_sha256=configuration_request['native_request_sha256'], managed=configuration_request['managed'],
            source=configuration_request['configuration_readback']['source'], execution_phase_id=configuration_request['execution_phase_id'],
            phase='baseline', operation='unprofiled',
            windows=[{key: item['provenance'][key] for key in ('run_id', 'window_id')} for item in receipt['measurement']], require_complete=False)
    if isinstance(baseline, dict) and 'cpu_execution' in baseline:
        from ergora.training.materials import validate_cpu_window_identity
        validate_cpu_window_identity(baseline['cpu_execution'], binding=binding,
            native_request_sha256=configuration_request['native_request_sha256'], managed=configuration_request['managed'],
            source=configuration_request['configuration_readback']['source'], execution_phase_id=configuration_request['execution_phase_id'],
            phase='baseline', operation='unprofiled',
            windows=[{key: item['provenance'][key] for key in ('run_id', 'window_id')} for item in receipt['measurement']], require_complete=False)
    if not isinstance(baseline, dict) or not baseline:
        reasons.append(_reason('missing_actual_workload', 'baseline'))
    else:
        if (baseline.get('commit') != manifest['baseline_commit'] or baseline.get('config_sha256') != manifest['base_config_sha256']
                or baseline.get('invariants') != configuration['observations']['baseline']['invariants']):
            raise ValueError('Baseline actual subject differs from the original baseline or observation')
        for key in ('initialization', 'inputs', 'workload', 'output_refs', 'run_ids'):
            if not baseline.get(key):
                reasons.append(_reason('missing_actual_workload', 'baseline.' + key))
        configuration_ref = baseline.get('configuration_ref')
        if configuration_ref is None:
            reasons.append(_reason('missing_actual_workload', 'baseline.configuration_ref'))
        elif configuration_ref.get('sha256') != manifest['base_config_sha256']:
            raise ValueError('Baseline actual raw configuration differs from its original base_config_sha256')
        workload = baseline.get('workload')
        if isinstance(workload, dict):
            for key in ('global_batch', 'microbatch', 'accumulation'):
                if (type(workload.get(key)) is not int or workload[key] <= 0
                        or workload[key] != configuration['observations']['baseline']['workload'].get(key)):
                    raise ValueError('Baseline actual workload count differs from its constructed configuration: ' + key)
            for key in ('source_samples_per_window', 'source_tokens_per_window', 'optimizer_updates', 'group_count'):
                if key in workload and workload[key] is not None and (type(workload[key]) is not int or workload[key] < 0):
                    raise ValueError('Baseline actual counts require nonnegative integers in their own units')
    if not isinstance(environment, dict) or not environment.get('report_ref'):
        reasons.append(_reason('missing_environment', 'environment'))
    elif read_artifact(environment['report_ref']).get('environment') != environment.get('observed'):
        raise ValueError('Baseline environment report differs from its actual observation')
    if not isinstance(receipt['measurement'], list) or not receipt['measurement']:
        reasons.append(_reason('missing_actual_workload', 'baseline.actual_windows'))
    if not isinstance(oracle, dict) or not oracle:
        reasons.append(_reason('missing_baseline_oracle', 'oracle'))
    else:
        protocol._exact(oracle, ('scheme', 'source_entrypoint', 'validation_contract_sha256', 'subject',
            'coverage', 'status', 'report_ref', 'input_refs', 'expected_refs'), 'Baseline oracle')
        if oracle['status'] not in ('PASS', 'FAIL', 'NOT_RUN'):
            raise ValueError('Baseline oracle has unsupported status')
        if oracle['status'] != 'PASS':
            reasons.append(_reason('oracle_not_run' if oracle['status'] == 'NOT_RUN' else 'oracle_failed', 'oracle.status', 'PASS', oracle['status']))
        else:
            source = receipt['source']
            if (oracle['source_entrypoint'] != source['entrypoint']
                    or oracle['validation_contract_sha256'] != manifest['validation_contract_sha256']):
                raise ValueError('Baseline oracle source or validation contract differs from its trusted source')
            subject = oracle['subject']
            if (not isinstance(subject, dict) or subject.get('arm') != 'baseline'
                    or subject.get('commit') != manifest['baseline_commit']
                    or subject.get('config_sha256') != manifest['base_config_sha256']
                    or subject.get('observation_sha256') != receipt['baseline_observation_sha256']
                    or subject.get('run_ids') != baseline.get('run_ids')
                    or subject.get('windows') != [window['provenance'] for window in receipt['measurement']]):
                raise ValueError('oracle_subject_mismatch: baseline oracle does not describe original baseline work')
            if not oracle['input_refs'] or not oracle['expected_refs'] or not oracle['report_ref']:
                raise ValueError('Baseline PASS oracle requires independent raw input, expected and report artifacts')
            report = read_artifact(oracle['report_ref'])
            if (report.get('kind') != 'baseline-output-oracle' or report.get('status') != 'PASS'
                    or report.get('subject') != subject or report.get('scheme') != oracle['scheme']
                    or report.get('coverage') != oracle['coverage']
                    or report.get('actual_refs') != baseline.get('output_refs')
                    or report.get('input_refs') != oracle['input_refs'] or report.get('expected_refs') != oracle['expected_refs']):
                raise ValueError('Baseline-specific actual oracle report differs from its receipt')
    return reasons, not reasons


def _measurement(receipt, evidence, manifest, artifacts, read_artifact, chain):
    """An archived window is historical; every current full pair still needs current raw work."""
    if receipt is None or not isinstance(receipt.get('measurement'), list) or not receipt['measurement'] or chain is None or chain.records['launch'] is None:
        return [_reason('historical_timing_only', 'measurement', observed='unavailable')]
    comparison = read_artifact(artifacts[evidence['comparison']['input']])
    windows, seen = [], set()
    for pair in comparison['pairs']:
        for arm in ('baseline', 'candidate'):
            item = pair[arm]
            ref = item.get('raw_ref')
            if not isinstance(ref, dict) or artifacts.get(ref.get('path')) != ref:
                raise ValueError('Full comparison requires indexed actual raw windows')
            raw = read_artifact(ref)
            provenance = raw.get('provenance')
            if (not isinstance(provenance, dict) or provenance.get('native_request_sha256') != chain.records['request']['native_request_sha256']
                    or provenance.get('launch_sha256') != chain.sha(chain.records['launch'])
                    or provenance.get('execution_phase_id') != chain.records['launch']['execution_phase_id']
                    or provenance.get('run_id') != item['run_id'] or not provenance.get('window_id')
                    or provenance['window_id'] in seen or raw.get('arm') != arm
                    or raw.get('elapsed_seconds') != item['elapsed_seconds'] or type(raw.get('source_samples')) is not int
                    or raw['source_samples'] != item['source_samples']
                    or raw.get('matched_input_fingerprint') != item['matched_input_fingerprint']
                    or raw.get('measurement_mode') != 'unprofiled' or raw.get('aggregation') != 'global_completion_window'):
                raise ValueError('Full comparison window is not actual work from this managed execution')
            seen.add(provenance['window_id'])
            if arm == 'baseline':
                windows.append({'pair_id': pair['pair_id'], 'order': pair['order'], 'run_id': item['run_id'],
                    'raw_ref': ref, 'provenance': provenance, 'elapsed_seconds': item['elapsed_seconds'],
                    'source_samples': item['source_samples'], 'unit': 'seconds',
                    'measurement_mode': 'unprofiled', 'aggregation': 'global_completion_window'})
    if receipt['measurement'] != windows or receipt['baseline'].get('run_ids') != [item['run_id'] for item in windows]:
        raise ValueError('Baseline measurement receipt differs from the original full pair windows')
    workload = receipt['baseline'].get('workload', {})
    samples = workload.get('source_samples_per_window')
    if samples is not None and (type(samples) is not int or samples <= 0 or any(item['source_samples'] != samples for item in windows)):
        raise ValueError('Baseline actual source samples differ from its measured windows')
    return []


def _reference_projection(projection, selected, request, request_sha256, observations, manifest):
    """The source declares its oracle relation; core keeps quality and timing separate."""
    import ergora.training.materials as materials

    projection = decode_record(materials.observation_bytes(projection))
    materials._exact(projection, ('scheme', 'baseline_observation_sha256', 'candidate_observation_sha256', 'invariants',
                        'relations', 'allowed_deltas', 'oracle_applicability'), 'Baseline reference projection')
    reference = selected['reference']
    anchor = reference['anchor']
    if (anchor['baseline_commit'] != request['binding']['baseline_sha']
            or anchor['base_config_sha256'] != manifest['base_config_sha256']
            or anchor['workload_fingerprint'] != manifest['workload_fingerprint']
            or anchor['baseline_id'] != manifest['baseline_id']):
        raise ValueError('Baseline reference anchor differs from the current baseline')
    if (not isinstance(projection['scheme'], str) or not projection['scheme']
            or projection['baseline_observation_sha256'] != materials.observation_sha256(observations['baseline'])
            or projection['candidate_observation_sha256'] != materials.observation_sha256(observations['candidate'])
            or projection['invariants'] != observations['baseline']['invariants']):
        raise ValueError('Baseline reference projection differs from the actual configuration observations')
    relations, deltas = projection['relations'], projection['allowed_deltas']
    if not isinstance(relations, list) or not isinstance(deltas, list) or not all(isinstance(key, str) for key in deltas):
        raise ValueError('Baseline reference requires explicit field relations and allowed deltas')
    fields, different, unsupported_units = set(), set(), []
    for relation in relations:
        materials._exact(relation, ('field', 'relation', 'reference', 'current', 'unit'), 'Baseline reference field relation')
        if (not isinstance(relation['field'], str) or not relation['field'] or relation['field'] in fields
                or relation['relation'] not in ('matched', 'different', 'unknown', 'not_applicable')
                or not isinstance(relation['unit'], str) or not relation['unit']):
            raise ValueError('Baseline reference has an unsupported field relation')
        if relation['unit'] not in ('samples', 'tokens', 'updates', 'groups', 'bytes', 'identity', 'not_applicable'):
            unsupported_units.append(relation['field'])
        fields.add(relation['field'])
        if (relation['unit'] in ('samples', 'tokens', 'updates', 'groups', 'bytes')
                and any(value is not None and (type(value) is not int or value < 0)
                        for value in (relation['reference'], relation['current']))):
            raise ValueError('Baseline reference counts must be nonnegative integers in declared units')
        if relation['relation'] == 'matched' and relation['reference'] != relation['current']:
            raise ValueError('Baseline reference claims unequal field values match')
        if relation['relation'] == 'different':
            different.add(relation['field'])
    if len(deltas) != len(set(deltas)) or not set(deltas) <= different:
        raise ValueError('Baseline reference allowed deltas must name actual different fields')
    applicability = projection['oracle_applicability']
    materials._exact(applicability, ('state', 'scheme', 'coverage', 'reasons'), 'Baseline oracle applicability')
    if applicability['state'] not in ('supported', 'unavailable', 'invalid') or not isinstance(applicability['reasons'], list):
        raise ValueError('Unsupported baseline oracle applicability')
    receipt, quality = reference['receipt'], reference['coverage']['quality']
    if receipt is not None and receipt.get('baseline') and receipt['baseline'].get('invariants') != projection['invariants']:
        raise ValueError('Baseline reference changes fixed model, precision or objective invariants')
    if quality.get('state') == 'invalid' or applicability['state'] == 'invalid':
        raise ValueError('Baseline reference is invalid for this target oracle')
    reusable = quality['baseline_scope_verified'] and applicability['state'] == 'supported' and not unsupported_units
    if reusable:
        assert receipt is not None
        if receipt['oracle']['scheme'] != applicability['scheme'] or receipt['oracle']['coverage'] != applicability['coverage']:
            raise ValueError('Baseline reference applicability does not match its actual baseline oracle scope')
    reasons = list(quality['reasons'])
    if unsupported_units:
        reasons.append(_reason('reader_unsupported', 'projection.relation_units', observed=unsupported_units))
    if not reusable:
        reasons.append(_reason('oracle_relation_unsupported', 'projection.oracle_applicability', observed=applicability['state']))
    return {'schema_version': 1, 'kind': 'baseline-reference-read', 'request_sha256': request_sha256,
            'binding': request['binding'], 'selector': request['baseline_reference'],
            'reference_sha256': selected['reference_sha256'], 'anchor_sha256': selected['anchor_sha256'],
            'inventory_sha256': reference['inventory']['sha256'],
            'candidate_observation_sha256': materials.observation_sha256(observations['candidate']), 'projection': projection,
            'quality': {'state': 'reusable' if reusable else 'unavailable', 'coverage': applicability['coverage'] if reusable else None,
                        'reasons': reasons},
            'timing': reference['coverage']['timing'], 'resources': reference['coverage']['resources'],
            'candidate_quality': 'not_evaluated', 'baseline_work_skipped': False,
            'independent_pair_supplied': False, 'promotion_approved': False}


def _baseline_reference(project, control_home, selector, *, inventory=None):
    """Inventory a fixed accepted archive with the same reader in public and managed processes."""
    from dataclasses import asdict

    import perfctl
    from perf_temporal.models import Binding, Experiment

    import ergora.training.execution_protocol as protocol
    from ergora.training.materials import input_descriptor, json_configuration, relative

    inventory = _Inventory() if inventory is None else inventory
    reference_entries = {}

    @overload
    def read_inventory(root, relative_path, label, expected=None, limit=1_048_576, *, evidence=True, optional: Literal[False] = False) -> bytes: ...

    @overload
    def read_inventory(root, relative_path, label, expected=None, limit=1_048_576, *, evidence=True, optional: Literal[True]) -> bytes | None: ...

    @overload
    def read_inventory(root, relative_path, label, expected=None, limit=1_048_576, *, evidence=True, optional: bool) -> bytes | None: ...

    def read_inventory(root, relative_path, label, expected=None, limit=1_048_576, *, evidence=True, optional: bool = False) -> bytes | None:
        original = inventory.read(root, relative_path, label, expected, limit, evidence=evidence, optional=optional)
        if original is not None and evidence:
            reference_entries.setdefault(Path(root) / relative_path,
                {'root': label, 'path': relative_path, 'bytes': len(original), 'sha256': hashlib.sha256(original).hexdigest()})
        return original

    project.registration(inventory)
    ident = project.core.slug(selector['experiment_id'])
    protocol._digest(selector['evidence_sha256'])
    prefix = f'training/projects/{project.project["id"]}/perf/experiments/{ident}/'
    archive_prefix = prefix + 'accepted-evidence/' + selector['evidence_sha256'] + '/'

    def read(relative):
        return read_inventory(project.root, relative, 'archive' if relative.startswith(archive_prefix) else 'job')

    def document(relative):
        return decode_record(read(relative))

    manifest_path = prefix + 'manifest.json'
    manifest_raw = read(manifest_path)
    manifest = decode_record(manifest_raw)
    perfctl.validate(manifest)
    if manifest['experiment_id'] != ident or manifest['local_project'] != project.project['id']:
        raise ValueError('Experiment does not belong to this project and native directory')
    manifest_sha = hashlib.sha256(manifest_raw).hexdigest()
    binding = asdict(Binding(ident, manifest_sha, manifest['candidate_commit'], manifest['baseline_commit']))
    frozen_path = 'training/manifests/' + ident + '.json'
    frozen_raw = read(frozen_path)
    if hashlib.sha256(frozen_raw).hexdigest() != manifest_sha:
        raise ValueError('Frozen manifest bytes differ from the project registry')
    frozen = decode_record(frozen_raw)
    if frozen['candidate_sha'] != binding['candidate_sha'] or frozen['baseline_sha'] != binding['baseline_sha']:
        raise ValueError('Manifest commit aliases differ from the original binding')
    spec = document('training/specs/' + ident + '.json')
    experiment = Experiment(**{**spec, 'binding': Binding(**spec['binding'])})
    experiment.validate()
    if (asdict(experiment.binding) != binding or experiment.manifest_uri != (project.root / frozen_path).as_uri()
            or experiment.max_run_seconds != manifest['max_run_seconds']):
        raise ValueError('Experiment spec differs from its frozen manifest binding')
    job_prefix = 'training/jobs/' + ident + '/'
    native = document(job_prefix + 'request.json')
    protocol._exact(native, ('schema_version', 'job_id', 'experiment', 'runner'), 'Native request')
    if (type(native['schema_version']) is not int or native['schema_version'] != 1
            or native['experiment'] != spec or native['job_id'] != 'local-perf-' + ident):
        raise ValueError('Native job request differs from the original experiment')
    runner = native['runner']
    if (runner['runner_template_id'] != manifest['runner_template_id'] or runner['project'] != project.project['id']
            or runner['repo'] != project.project['repo']):
        raise ValueError('Original runner does not belong to the selected project and Git repository')
    try:
        started = document(job_prefix + 'started.json')
    except FileNotFoundError:
        started = None
    result = document(job_prefix + 'result.json')
    for value in (started, result):
        if value is not None and (value['binding'] != binding or value['job_id'] != native['job_id']):
            raise ValueError('Training job result differs from its original request or binding')
    if result['state'] != 'SUCCEEDED' or result.get('gate') is None:
        raise ValueError('Baseline reference requires a successful original accepted job result')
    gate_ref = result['gate']
    gate_path = job_prefix + 'gate-report.json'
    if gate_ref['report'] != str(project.root / gate_path):
        raise ValueError('Gate report is outside the original experiment job')
    gate_raw = read(gate_path)
    if hashlib.sha256(gate_raw).hexdigest() != gate_ref['report_sha256']:
        raise ValueError('Gate report bytes differ from the original result SHA')
    gate = decode_record(gate_raw)
    if gate['binding'] != binding or gate['manifest_sha256'] != manifest_sha:
        raise ValueError('Gate report belongs to another experiment manifest')
    if gate['passed'] is not True or gate['evidence_sha256'] != selector['evidence_sha256']:
        raise ValueError('Baseline reference requires the exact accepted original evidence SHA-256')
    archive, _ = _accepted_archive(project, ident, binding, manifest['baseline_id'], gate, read)
    folder = Path(archive['path'])
    inputs = input_descriptor(manifest)
    if inputs is not None and inputs['kind'] == 'prepared-json':
        for arm in ('baseline', 'candidate'):
            item = inputs[arm]
            raw = read_inventory(project.root, item['path'], 'job', item['sha256'])
            if len(raw) != item['bytes']:
                raise ValueError('Configuration material bytes differ from the original manifest: ' + arm)
            json_configuration(raw)
    fence_raw = read_inventory(project.root, 'training/fences/' + ident + '.json', 'execution', optional=True)
    fence = None if fence_raw is None else decode_record(fence_raw)
    if fence is not None and fence['binding'] != binding:
        raise ValueError('Training fence belongs to another immutable binding')
    artifacts = archive['evidence']['artifacts']
    if len(artifacts) > 256:
        raise ValueError('capacity_exceeded: baseline archive contains more than 256 artifacts')
    indexed = {}
    total = inventory.total
    for item in artifacts:
        # Inspect all ordinary file sizes before consuming the complete index.
        path = folder / relative(item['path'])
        descriptor = protocol._fd(path)
        try:
            size = os.fstat(descriptor).st_size
        finally:
            os.close(descriptor)
        total += 0 if path in inventory.originals else size
        if size > 16 * 1_048_576 or total > 64 * 1_048_576:
            raise ValueError('capacity_exceeded: complete baseline reference archive')
    for item in artifacts:
        protocol._exact(item, ('path', 'sha256'), 'Original artifact index')
        relative(item['path'])
        protocol._digest(item['sha256'])
        raw = read_inventory(folder, item['path'], 'archive', item['sha256'], 16 * 1_048_576)
        indexed[item['path']] = {**item, 'bytes': len(raw)}

    def artifact(ref):
        if indexed.get(ref.get('path')) != ref:
            raise ValueError('Baseline reference has an unindexed transitive artifact')
        raw = inventory.originals[folder / ref['path']].raw
        if len(raw) > 1_048_576:
            raise ValueError('capacity_exceeded: baseline JSON metadata exceeds 1 MiB')
        return decode_record(raw)

    saved = protocol.ExecutionRecords(project.project, ident, control_home)
    required = [*(saved.folder / (name + '.json') for name in ('request', 'launch', 'attempt', 'ack')),
                saved.budget / 'owner.json', *(saved.budget.parent / (ident + suffix) for suffix in ('.intent.json', '.attempt.json', '.result.json'))]
    context_missing = []
    for path in (*required, saved.folder / 'stopped.json'):
        try:
            original = read_inventory(project.root, path.relative_to(project.root).as_posix(),
                'execution' if path.is_relative_to(saved.folder) else 'budget', limit=16 * 1_048_576)
            value = decode_record(original)
            if path == saved.budget / 'owner.json':
                protocol.owner_record(value)
        except FileNotFoundError:
            if path in required:
                context_missing.append(path.relative_to(project.root).as_posix())
    chain = saved.load() if not context_missing else None
    stop = (chain.observe(durable=True) if chain is not None else
            {'reap_record_observed': None, 'executor_stop_confirmed': None, 'durable_stop_confirmed': None})
    if chain is not None:
        for path, raw in chain.originals.items():
            label = 'execution' if path.is_relative_to(chain.folder) else 'budget' if path.is_relative_to(chain.budget.parent) else 'job'
            read_inventory(project.root, path.relative_to(project.root).as_posix(),
                           label, hashlib.sha256(raw).hexdigest(), 16 * 1_048_576)
    configuration_request = None
    try:
        raw = read_inventory(saved.folder.parent, 'configuration-request.json', 'job', limit=16 * 1_048_576)
        if chain is not None:
            chain.originals[chain.folder.parent / 'configuration-request.json'] = raw
        configuration_request = decode_record(raw)
    except FileNotFoundError:
        pass
    # Cycle paths are derived from the original intent; never follow receipt URIs.
    if chain is not None and chain.intent is not None and chain.intent.get('budget') is not None:
        cycle_id = project.core.slug(chain.intent['budget']['cycle_id'])
        cycle = Path(control_home) / 'training-cycles' / project.project['id'] / cycle_id
        for name in ('cycle.json', 'authorization.json', 'ready.json'):
            relative_path = (cycle / name).relative_to(control_home).as_posix()
            try:
                decode_record(read_inventory(Path(control_home), relative_path, 'budget', limit=16 * 1_048_576))
            except FileNotFoundError:
                context_missing.append(relative_path)
        if not context_missing:
            assert chain.owner is not None
            authorization = decode_record(inventory.originals[cycle / 'authorization.json'].raw)
            ready = decode_record(inventory.originals[cycle / 'ready.json'].raw)
            if (authorization['sha256'] != chain.owner['authorization_sha256']
                    or chain.sha({key: value for key, value in authorization.items() if key != 'sha256'}) != authorization['sha256']
                    or hashlib.sha256(inventory.originals[cycle / 'cycle.json'].raw).hexdigest() != authorization['input_sha256']
                    or chain.sha(ready) != chain.owner['execution_capability']['cycle_ready_sha256']
                    or ready['authorization_sha256'] != authorization['sha256']):
                raise ValueError('Baseline reference cycle authorization or ready binding changed')
    configuration = artifact(indexed['configuration-receipt.json']) if 'configuration-receipt.json' in indexed else None
    receipt = artifact(indexed['baseline-reference-receipt.json']) if 'baseline-reference-receipt.json' in indexed else None
    source_name = 'baseline-reference-execution-sources.json'
    source_manifest = artifact(indexed[source_name]) if source_name in indexed else None

    def source_raw(name):
        return inventory.originals[folder / name].raw if name in indexed else None
    capability = chain.owner.get('execution_capability') if chain is not None and chain.owner else None
    source = (protocol.observe_source_manifest(capability, source_manifest,
        source_raw('baseline-reference-protocol-source.py.txt'), source_raw('baseline-reference-native-descriptor.json'))
        if capability else {'state': 'unavailable', 'reasons': ['source_manifest_unavailable']})
    source['reasons'] = [_reason(code, 'execution_source') for code in source['reasons']]
    if source_manifest is not None:
        _artifact_refs(source_manifest, indexed)
    source['manifest_ref'] = indexed.get(source_name)
    quality_reasons, baseline_verified = _receipt_coverage(receipt, configuration, configuration_request, archive['manifest'],
        binding, indexed, artifact, chain)
    if receipt is not None:
        inventory_ref = indexed.get('baseline-reference-source-inventory.raw')
        if inventory_ref is None or inventory_ref['sha256'] != receipt['source']['inventory_sha256']:
            raise ValueError('Baseline trusted driver source inventory is missing or mismatched')
        records = inventory.originals[folder / inventory_ref['path']].raw.split(b'\0')
        paths = []
        for record in filter(None, records):
            metadata, name = record.split(b'\t', 1)
            mode, kind, blob = metadata.split(b' ')
            relative(name.decode('utf-8'))
            if mode not in (b'100644', b'100755') or kind != b'blob' or len(blob) != 40:
                raise ValueError('Baseline source inventory contains unsupported tracked objects')
            paths.append(name.decode('utf-8'))
        if receipt['source']['entrypoint'] not in paths or len(paths) != len(set(paths)):
            raise ValueError('Baseline oracle source is absent from its complete inventory')
    facts = {key: stop[key] for key in ('reap_record_observed', 'executor_stop_confirmed', 'durable_stop_confirmed')}
    stopped = chain.records['stopped'] if chain is not None else None
    cleanup_verified = (source['state'] == 'verified' and all(value is True for value in facts.values())
                        and stopped is not None and stopped['process']['status'] == 'succeeded'
                        and stopped['process']['returncode'] == 0 and fence is None and not context_missing)
    if context_missing:
        quality_reasons.append(_reason('reader_unsupported', 'execution_context', 'complete original context', context_missing))
    if source['state'] != 'verified':
        quality_reasons.append(_reason('source_manifest_unavailable', 'execution_source'))
    if not cleanup_verified:
        quality_reasons.append(_reason('cleanup_unconfirmed', 'cleanup', observed=facts))
    timing_reasons = _measurement(receipt, archive['evidence'], archive['manifest'], indexed, artifact, chain)
    if not cleanup_verified:
        timing_reasons.append(_reason('cleanup_unconfirmed', 'cleanup'))
    if receipt is None or not receipt.get('environment'):
        timing_reasons.append(_reason('missing_environment', 'environment'))
    resources = _resource_coverage([] if receipt is None else receipt['resources'], indexed, artifact)
    baseline = archive['baseline']
    anchor = {'baseline_snapshot_sha256': archive['gate_result']['baseline_snapshot_sha256'],
              'baseline_id': baseline['baseline_id'], 'baseline_commit': baseline['commit'],
              'base_config_sha256': baseline['config_sha256'], 'workload_fingerprint': baseline['workload_fingerprint']}
    inventory.confirm()
    entries = sorted(reference_entries.values(), key=lambda item: (item['root'], item['path']))
    if receipt is not None:
        # Locations remain in the authenticated raw receipt/report inventory.
        # The reference exposes their code/build identity without making the
        # original checkout or interpreter pathname part of its projection.
        receipt = {**receipt, 'source': {key: value for key, value in receipt['source'].items() if key != 'repo'}}
        environment = receipt.get('environment')
        if isinstance(environment, dict) and isinstance(environment.get('observed'), dict):
            receipt['environment'] = {**environment, 'observed': {
                key: value for key, value in environment['observed'].items() if key != 'executable'}}
    reference = {'schema_version': 1, 'kind': 'baseline-reference',
        'source': {'project': project.project['id'], 'registration_sha256': project.project['registration']['sha256'],
                   'experiment_id': ident, 'binding': binding, 'evidence_sha256': selector['evidence_sha256'],
                   'gate_report_sha256': hashlib.sha256(gate_raw).hexdigest(),
                   'archive_gate_sha256': hashlib.sha256(inventory.originals[folder / 'gate-result.json'].raw).hexdigest()},
        'anchor': anchor, 'inventory': {'entries': entries, 'sha256': project.sha(entries)}, 'receipt': receipt,
        'coverage': {'inventory': 'complete', 'applicability': 'not_requested', 'execution_source': source,
            'cleanup': {'state': 'verified' if cleanup_verified else 'unavailable', 'original_stop_facts': facts,
                        'stopped_record_present': saved.folder / 'stopped.json' in inventory.originals,
                        'reasons': [] if cleanup_verified else [_reason('cleanup_unconfirmed', 'cleanup')]},
            'quality': {'state': 'invalid' if any(reason['code'] == 'oracle_failed' for reason in quality_reasons) else 'unavailable',
                        'baseline_scope_verified': baseline_verified and not quality_reasons,
                        'reasons': quality_reasons},
            'timing': {'state': 'unavailable' if timing_reasons else 'historical_only', 'reasons': timing_reasons},
            'resources': resources}}
    result = {'reference': reference, 'reference_sha256': project.sha(reference), 'anchor_sha256': project.sha(anchor),
              'read_only': True, 'runtime_status': 'not_queried'}
    # Diagnostics are read only from the original immutable archive. Absence
    # retains the old reference bytes/identity and never triggers recollection.
    if 'profile-receipt.json' in indexed:
        policy = manifest['execution'].get('profile')
        if policy is None or configuration_request is None or chain is None:
            raise ValueError('Baseline diagnostic receipt lacks its original explicit policy/request')
        diagnostics = profile_bundle(folder, policy, request={**configuration_request,
            '_raw_sha256': hashlib.sha256(chain.originals[chain.folder.parent / 'configuration-request.json']).hexdigest()}, inventory=inventory)
        result['diagnostics'] = {key: value for key, value in diagnostics.items() if key != 'inventory'}
    if manifest.get('execution', {}).get('cpu_contract') is not None:
        if configuration_request is None or chain is None or chain.owner is None:
            raise ValueError('Original CPU contract material has no complete managed configuration context')
        result['cpu_contract'] = resolve('cpu_contract_evidence', cpu_contract_evidence)(folder, configuration_request, manifest, inventory=inventory)
        result['cpu_owner'] = {key: chain.owner[key] for key in ('pid', 'start_ticks', 'boot_id')}
        result['cpu_materials'] = {'output': str(folder), 'request': configuration_request, 'manifest': manifest}
    inventory.confirm()
    return result


def baseline_reference(payload):
    from ergora.training.runtime.context import _TrainingProject

    if payload['project'].get('_original_registration') is not None:
        raise ValueError('Baseline reference does not support registration recovery')
    project = _TrainingProject(payload)
    return resolve('_baseline_reference', _baseline_reference)(project, payload['control_home'], payload)
