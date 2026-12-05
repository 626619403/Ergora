"""Artifact selection and verification against the original archive index."""

def artifact_window(raw, item, payload):
    text = raw.decode('utf-8')
    if '\0' in text:
        raise ValueError('Selected artifact contains NUL; only UTF-8 text evidence is supported')
    offset = payload['offset']
    if offset > len(text):
        raise ValueError('Artifact character offset exceeds the original text length')
    stop = min(offset + payload['limit'], len(text))
    return {'path': item['path'], 'sha256': item['sha256'], 'bytes': len(raw), 'characters': len(text),
        'offset': offset, 'limit': payload['limit'], 'next_offset': stop if stop < len(text) else None, 'text': text[offset:stop]}


def reason(code, field, expected=None, observed=None, source_ref=None):
    return {'code': code, 'field': field, 'expected': expected, 'observed': observed, 'source_ref': source_ref}


def verify_artifact_refs(value, artifacts):
    """Every explicit receipt reference must resolve to the original complete index."""
    if isinstance(value, dict):
        if 'path' in value and ('sha256' in value or 'bytes' in value):
            if set(value) != {'path', 'sha256', 'bytes'}:
                raise ValueError('Baseline receipt requires exact artifact reference identities')
            if artifacts.get(value['path']) != value:
                raise ValueError('Baseline receipt references an unindexed or mismatched artifact')
        else:
            for child in value.values():
                verify_artifact_refs(child, artifacts)
    elif isinstance(value, list):
        for child in value:
            verify_artifact_refs(child, artifacts)


def retained_artifact(retained, payload):
    if payload.get('screen_result_sha256') is not None or payload['evidence_sha256'] != retained['evidence_sha256']:
        raise ValueError('Retained artifact read requires the exact retained evidence SHA-256')
    item = next((artifact for artifact in retained['evidence']['artifacts'] if artifact['path'] == payload['artifact']), None)
    if item is None:
        raise ValueError('Selected artifact is absent from the original retained evidence index')
    return item
