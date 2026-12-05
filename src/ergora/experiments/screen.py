"""Compare verified screen observations with their selected historical baseline."""

import math

from ergora.experiments.archive import reason
from ergora.experiments.contracts import exact_record_fields, match_record, require_cpu_window_contract
from ergora.storage.assets import canonical_sha256


def screen_decision(data, plan, workload, windows, not_run, resources, receipt, reference, underwork, failures, resource_failure):
    policy = plan['screening']
    relation = receipt['projection']
    allowed = set(relation['allowed_deltas'])
    comparable = (receipt['quality']['state'] == 'reusable' and receipt['timing']['state'] == 'historical_only'
        and relation['scheme'] == policy['comparison_scheme']
        and all(item['relation'] in ('matched', 'not_applicable') or (item['relation'] == 'different' and item['field'] in allowed)
                for item in relation['relations']))
    historical = reference.get('receipt')
    environment = historical.get('environment') if isinstance(historical, dict) else None
    comparable &= bool(environment and canonical_sha256(workload['scope'].get('environment')) == canonical_sha256(environment.get('observed')))
    rate = (sum(window['effective_work'] for window in windows) / sum(window['elapsed_seconds'] for window in windows)
            if not underwork else None)
    change = None
    if comparable and not failures and not resource_failure:
        if policy['target'] == 'throughput':
            measured = historical.get('measurement', [])
            if measured and all(item['elapsed_seconds'] > 0 for item in measured):
                baseline_rate = sum(item['source_samples'] for item in measured) / sum(item['elapsed_seconds'] for item in measured)
                if plan['window']['unit'] == 'source_samples' and baseline_rate > 0 and rate is not None:
                    change = rate / baseline_rate - 1
        else:
            actual = next(item for item in resources if item['metric'] == policy['target'])
            old = next((item for item in receipt['resources']['metrics'] if item['metric'] == policy['target']
                        and all(item[key] == actual[key] for key in ('unit', 'scope', 'aggregation'))), None)
            if receipt['resources']['state'] == 'observed' and old and old['observed'] > 0 and actual['state'] == 'OBSERVED':
                change = 1 - actual['observed'] / old['observed']
    rejected = bool(failures or resource_failure)
    if rejected:
        performance, decision = 'unavailable', 'rejected'
    elif change is None:
        performance, decision = 'unavailable', 'inconclusive'
    elif change <= policy['minimum_improvement_fraction']:
        performance, decision = 'no_gain', 'stop_direction'
    elif change <= policy['minimum_improvement_fraction'] + policy['noise_fraction']:
        performance, decision = 'below_noise', 'stop_direction'
    else:
        performance, decision = 'promising', 'promising'
    return {'requested_tier': 'screened', 'achieved_quality_tier': 'none' if rejected else 'screened',
        'workload': workload, 'windows': windows, 'checks': data['checks'], 'checks_not_run': not_run,
        'resources': resources, 'reference': {key: receipt[key] for key in
            ('selector', 'reference_sha256', 'anchor_sha256', 'inventory_sha256', 'quality', 'timing', 'resources')},
        'performance_state': performance, 'decision': decision, 'throughput': rate, 'change_fraction': change,
        'reasons': data['reasons'] + ([] if comparable else [reason('comparison_unavailable', 'performance')])}


def verify_screen(data, request, plan, read, first_failure, validate_cpu_window_identity):
    """Verify actual work, oracle coverage, raw artifacts and the frozen baseline."""
    workload = data['workload']
    exact_record_fields(workload, ('input_plan', 'warmup_work', 'scope'), 'Screen workload')
    match_record(workload['input_plan'], plan['input_plan'], 'Screen actual input plan')
    if (type(workload['warmup_work']) is not int or not 0 <= workload['warmup_work'] <= plan['window']['warmup_maximum_work']
            or not isinstance(workload['scope'], dict) or not workload['scope']):
        raise ValueError('Screen workload lacks actual bounded warmup or scope')
    if not isinstance(data['reasons'], list):
        raise ValueError('Screen reasons must be a complete list')
    windows = data['windows']
    if not isinstance(windows, list) or not 1 <= len(windows) <= plan['window']['maximum_windows']:
        raise ValueError('Screen has no complete bounded candidate windows')
    by_window, runs, underwork = {}, set(), False
    for window in windows:
        exact_record_fields(window, ('provenance', 'input_ref', 'unit', 'effective_work', 'updates', 'measurement_mode',
                                'aggregation', 'rank_coverage', 'elapsed_seconds', 'raw_ref'), 'Screen window')
        provenance = window['provenance']
        exact_record_fields(provenance, ('native_request_sha256', 'launch_sha256', 'execution_phase_id', 'run_id', 'window_id'), 'Screen window provenance')
        if (any(provenance[key] != value for key, value in {'native_request_sha256': request['native_request_sha256'],
                'launch_sha256': request['managed']['launch_sha256'], 'execution_phase_id': request['execution_phase_id']}.items())
                or any(not isinstance(provenance[key], str) or not provenance[key] for key in ('run_id', 'window_id'))
                or provenance['run_id'] in runs or provenance['window_id'] in by_window):
            raise ValueError('Screen window does not belong to this original execution')
        work, elapsed = window['effective_work'], window['elapsed_seconds']
        if (type(work) is not int or not 0 <= work <= plan['window']['maximum_work']
                or type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0
                or (work > 0 and elapsed <= 0) or window['unit'] != plan['window']['unit']
                or window['measurement_mode'] != 'unprofiled' or window['aggregation'] != 'global_completion_window'
                or not ((type(window['updates']) is int and window['updates'] >= 0) or window['updates'] == 'not-applicable')):
            raise ValueError('Screen window has unsupported work, timing or measurement semantics')
        coverage = window['rank_coverage']
        exact_record_fields(coverage, ('expected', 'completed'), 'Screen rank coverage')
        if (not isinstance(coverage['expected'], list) or not coverage['expected']
                or any(type(rank) is not int or rank < 0 for rank in coverage['expected'])
                or len(set(coverage['expected'])) != len(coverage['expected'])
                or canonical_sha256(coverage['completed']) != canonical_sha256(coverage['expected'])):
            raise ValueError('Screen window lacks global rank completion')
        raw = read(window['raw_ref'])
        match_record({key: raw.get(key) for key in window if key != 'raw_ref'},
                        {key: value for key, value in window.items() if key != 'raw_ref'}, 'Screen actual raw window')
        raw_input = read(window['input_ref'])
        match_record(raw_input.get('input_plan'), plan['input_plan'], 'Screen raw input identity')
        if type(raw_input.get('effective_work')) is not int or raw_input['effective_work'] != work:
            raise ValueError('Screen raw input effective work differs from its window')
        by_window[provenance['window_id']] = window
        runs.add(provenance['run_id'])
        underwork |= work < plan['window']['minimum_work'] or elapsed <= 0
    if sum(window['elapsed_seconds'] for window in windows) > plan['window']['maximum_seconds']:
        raise ValueError('Screen measured windows exceed their frozen execution walltime')
    expected_checks = {check['id']: check for check in plan['checks']}
    seen, failures = set(), []
    if not isinstance(data['checks'], list) or not isinstance(data['checks_not_run'], list):
        raise ValueError('Screen check coverage is incomplete')
    for check in data['checks']:
        exact_record_fields(check, ('id', 'kind', 'contract_sha256', 'subject', 'status', 'report_ref', 'input_refs', 'expected_refs', 'coverage'), 'Screen check result')
        expected = expected_checks.get(check['id'])
        if (expected is None or any(check[key] != expected[key] for key in ('kind', 'contract_sha256'))
                or check['status'] not in ('PASS', 'FAIL') or not isinstance(check['coverage'], dict) or not check['coverage']):
            raise ValueError('Screen check differs from its trusted oracle contract')
        subject = check['subject']
        exact_record_fields(subject, ('window_id', 'rank'), 'Screen check subject')
        window = by_window.get(subject['window_id'])
        if window is None or type(subject['rank']) is not int or subject['rank'] not in window['rank_coverage']['completed']:
            raise ValueError('Screen check has no actual candidate window/rank')
        check_key = (check['id'], subject['window_id'], subject['rank'])
        if check_key in seen:
            raise ValueError('Duplicate screen check for the same window and rank')
        if (not isinstance(check['input_refs'], list) or not check['input_refs'] or not isinstance(check['expected_refs'], list)
                or (check['kind'] == 'behavior' and not check['expected_refs'])):
            raise ValueError('Screen check lacks actual inputs or independent expected outputs')
        for ref in (*check['input_refs'], *check['expected_refs']):
            read(ref, metadata=False)
        report = read(check['report_ref'])
        expected_report = {'kind': 'screen-check', 'check_id': check['id'], 'check_kind': check['kind'],
            **{key: check[key] for key in ('contract_sha256', 'subject', 'status', 'input_refs', 'expected_refs', 'coverage')}}
        match_record({key: report.get(key) for key in expected_report}, expected_report, 'Screen original oracle report')
        seen.add(check_key)
        if check['status'] == 'FAIL':
            failures.append(check)
    not_run = data['checks_not_run']
    last_window = windows[-1]['provenance']['window_id']
    last_seen = {key[0] for key in seen if key[1] == last_window}
    if (not all(isinstance(key, str) for key in not_run) or len(set(not_run)) != len(not_run)
            or last_seen & set(not_run) or last_seen | set(not_run) != set(expected_checks)):
        raise ValueError('Screen check coverage omits or duplicates a frozen required check')
    for window in windows[:-1] if failures else windows:
        if window['effective_work'] < plan['window']['minimum_work'] or window['elapsed_seconds'] <= 0:
            raise ValueError('Screen completed window lacks required work before a later failure')
        if any((key, window['provenance']['window_id'], rank) not in seen
               for key in expected_checks for rank in window['rank_coverage']['completed']):
            raise ValueError('Screen required checks do not cover every completed candidate window/rank')
    if failures:
        if first_failure is None:
            raise ValueError('first_failure_unknown: source did not durably record its first failed check')
        failure = first_failure['failure']
        matching = [check for check in failures if check['id'] == failure['check_id'] and
                    check['subject'] == {'window_id': failure['window_id'], 'rank': failure['rank']}]
        if not matching or failure['window_id'] != windows[-1]['provenance']['window_id']:
            raise ValueError('Screen continued candidate windows after its first observed failure')
        for ref in failure['diagnostic_refs']:
            read(ref, metadata=False)
    elif first_failure is not None or underwork or not_run:
        raise ValueError('Screen required work or checks are missing without an observed failure')
    if 'core_cpu_execution' in workload['scope']:
        require_cpu_window_contract(workload['scope']['core_cpu_execution'], request)
        validate_cpu_window_identity(workload['scope']['core_cpu_execution'], binding=request['binding'],
            native_request_sha256=request['native_request_sha256'], managed=request['managed'],
            source=request['configuration_readback']['source'], execution_phase_id=request['execution_phase_id'],
            phase='screen', operation='unprofiled',
            windows=[{key: item['provenance'][key] for key in ('run_id', 'window_id')} for item in windows], require_complete=False)
    if 'cpu_execution' in workload['scope']:
        validate_cpu_window_identity(workload['scope']['cpu_execution'], binding=request['binding'],
            native_request_sha256=request['native_request_sha256'], managed=request['managed'],
            source=request['configuration_readback']['source'], execution_phase_id=request['execution_phase_id'],
            phase='screen', operation='unprofiled',
            windows=[{key: item['provenance'][key] for key in ('run_id', 'window_id')} for item in windows], require_complete=False)
    resources, resource_failure = [], False
    supplied = {}
    if not isinstance(data['resources'], list):
        raise ValueError('Screen resources must be a bounded observation list')
    for metric in data['resources']:
        exact_record_fields(metric, ('metric', 'unit', 'scope', 'aggregation', 'state', 'observed', 'report_ref'), 'Screen resource observation')
        if metric['metric'] in supplied:
            raise ValueError('Duplicate screen resource observation')
        supplied[metric['metric']] = metric
    for expected in plan['resources']:
        metric = supplied.pop(expected['metric'], {'metric': expected['metric'], 'unit': expected['unit'], 'scope': expected['scope'],
            'aggregation': expected['aggregation'], 'state': 'NOT_RUN', 'observed': None, 'report_ref': None})
        match_record({key: metric[key] for key in ('metric', 'unit', 'scope', 'aggregation')},
                        {key: expected[key] for key in ('metric', 'unit', 'scope', 'aggregation')}, 'Screen resource scope')
        if metric['state'] == 'NOT_RUN':
            if metric['observed'] is not None or metric['report_ref'] is not None or expected['required']:
                raise ValueError('blocked: current required screen resource was not measured')
        elif (metric['state'] != 'OBSERVED' or type(metric['observed']) not in (int, float)
                or not math.isfinite(metric['observed']) or metric['observed'] < 0):
            raise ValueError('Screen resource is not an actual finite measurement')
        else:
            match_record(read(metric['report_ref']).get('metric'),
                            {key: value for key, value in metric.items() if key != 'report_ref'}, 'Screen raw resource report')
            resource_failure |= expected['required'] and expected['limit'] is not None and metric['observed'] > expected['limit']
        resources.append({**metric, 'required': expected['required'], 'limit': expected['limit']})
    if supplied:
        raise ValueError('Screen source reported an undeclared resource')
    receipt = read({'path': 'baseline-reference-read.json'})
    projection = read({'path': 'baseline-reference-projection.json'})
    reference = projection['reference']
    match_record(projection['reference_sha256'], request['baseline_reference']['reference_sha256'], 'Screen reference selector')
    match_record(reference, reference, 'Screen reference')
    if (canonical_sha256(reference) != projection['reference_sha256']
            or receipt['selector'] != request['baseline_reference'] or receipt['binding'] != request['binding']
            or receipt['reference_sha256'] != projection['reference_sha256']
            or receipt['anchor_sha256'] != projection['anchor_sha256']
            or receipt['request_sha256'] != request['_raw_sha256']):
        raise ValueError('Screen reference read differs from the actual same-context request')
    return screen_decision(data, plan, workload, windows, not_run, resources, receipt, reference, underwork, failures, resource_failure)
