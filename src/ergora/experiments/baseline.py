"""Verify original paired measurements and project baseline applicability."""

from ergora.experiments.archive import reason
from ergora.experiments.contracts import exact_fields, observation_sha256
from ergora.storage.assets import decode_record, observation_bytes


def measurement(receipt, evidence, manifest, artifacts, read_artifact, chain):
    """An archived window is historical; every current full pair still needs current raw work."""
    if receipt is None or not isinstance(receipt.get('measurement'), list) or not receipt['measurement'] or chain is None or chain.records['launch'] is None:
        return [reason('historical_timing_only', 'measurement', observed='unavailable')]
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


def reference_projection(projection, selected, request, request_sha256, observations, manifest):
    """The source declares its oracle relation; core keeps quality and timing separate."""

    projection = decode_record(observation_bytes(projection))
    exact_fields(projection, ('scheme', 'baseline_observation_sha256', 'candidate_observation_sha256', 'invariants',
                        'relations', 'allowed_deltas', 'oracle_applicability'), 'Baseline reference projection')
    reference = selected['reference']
    anchor = reference['anchor']
    if (anchor['baseline_commit'] != request['binding']['baseline_sha']
            or anchor['base_config_sha256'] != manifest['base_config_sha256']
            or anchor['workload_fingerprint'] != manifest['workload_fingerprint']
            or anchor['baseline_id'] != manifest['baseline_id']):
        raise ValueError('Baseline reference anchor differs from the current baseline')
    if (not isinstance(projection['scheme'], str) or not projection['scheme']
            or projection['baseline_observation_sha256'] != observation_sha256(observations['baseline'])
            or projection['candidate_observation_sha256'] != observation_sha256(observations['candidate'])
            or projection['invariants'] != observations['baseline']['invariants']):
        raise ValueError('Baseline reference projection differs from the actual configuration observations')
    relations, deltas = projection['relations'], projection['allowed_deltas']
    if not isinstance(relations, list) or not isinstance(deltas, list) or not all(isinstance(key, str) for key in deltas):
        raise ValueError('Baseline reference requires explicit field relations and allowed deltas')
    fields, different, unsupported_units = set(), set(), []
    for relation in relations:
        exact_fields(relation, ('field', 'relation', 'reference', 'current', 'unit'), 'Baseline reference field relation')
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
    exact_fields(applicability, ('state', 'scheme', 'coverage', 'reasons'), 'Baseline oracle applicability')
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
        reasons.append(reason('reader_unsupported', 'projection.relation_units', observed=unsupported_units))
    if not reusable:
        reasons.append(reason('oracle_relation_unsupported', 'projection.oracle_applicability', observed=applicability['state']))
    return {'schema_version': 1, 'kind': 'baseline-reference-read', 'request_sha256': request_sha256,
            'binding': request['binding'], 'selector': request['baseline_reference'],
            'reference_sha256': selected['reference_sha256'], 'anchor_sha256': selected['anchor_sha256'],
            'inventory_sha256': reference['inventory']['sha256'],
            'candidate_observation_sha256': observation_sha256(observations['candidate']), 'projection': projection,
            'quality': {'state': 'reusable' if reusable else 'unavailable', 'coverage': applicability['coverage'] if reusable else None,
                        'reasons': reasons},
            'timing': reference['coverage']['timing'], 'resources': reference['coverage']['resources'],
            'candidate_quality': 'not_evaluated', 'baseline_work_skipped': False,
            'independent_pair_supplied': False, 'promotion_approved': False}
