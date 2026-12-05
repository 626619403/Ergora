"""Authenticate an original signed GitHub workflow notice for a selected Campaign task."""

from ergora.runtime.github_actions_notice import validate_source as validate_source
from ergora.runtime.github_actions_notice import verify_event, verify_signature
from ergora.storage.assets import parse_json


def authenticate(source, raw, signature):
    digest = verify_signature(source, raw, signature)
    event = parse_json(raw.decode('utf-8'), 'GitHub Actions notice', finite=True, bounded=True)
    verify_event(source, event)
    return digest
