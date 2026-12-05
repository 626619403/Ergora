import json
import os

import pytest

import ergora.configuration.installation as native_resources


def test_native_source_protocol_has_one_complete_training_identity(prepared_training_installation):
    root, receipt = prepared_training_installation
    assert native_resources.validate_installation(root, training=True) == root.resolve()
    assert native_resources.validate_installation(root) == root.resolve()
    assert receipt == {'status': 'source_prepared', 'protocol': native_resources.TRAINING_PROTOCOL,
        'installation': str(root.resolve()), 'dependencies_installed': False,
        'runtime_started': False, 'execution_authorized': False}
    assert not (root / '.venv').exists()
    assert (root / 'compare_runs.py').read_bytes() == (native_resources.RESOURCE_DIRECTORY / 'compare_runs.py').read_bytes()


def test_source_capability_pins_complete_current_gate_and_offline_saved_shape(
        prepared_training_installation, tmp_path, monkeypatch):
    import shutil
    import venv
    from copy import deepcopy

    import ergora.experiments.execution_records as protocol

    source, _ = prepared_training_installation
    root = tmp_path / 'source-capability'
    shutil.copytree(source, root)
    venv.EnvBuilder(with_pip=False).create(root / '.venv')
    cap = protocol.source_capability(root, {'original': 'ready'})
    assert {'experiments/configuration.py', 'experiments/setup.py', 'experiments/preparation.py',
            'data/schemas/training-cycle.json', 'data/training/installation.json'} <= set(cap['gate_sources'])
    protocol.validate_sources(cap)
    owner = {'schema_version': 2, 'intent_sha256': 'a' * 64, 'authorization_sha256': 'b' * 64,
        'pid': 1, 'start_ticks': '0', 'boot_id': '0' * 36, 'context_sha256': 'c' * 64,
        'execution_capability': cap}
    root.rename(root.with_name(root.name + '-unavailable'))
    assert protocol.owner_record(owner) == owner
    with pytest.raises(OSError):
        protocol.validate_sources(cap)
    root.with_name(root.name + '-unavailable').rename(root)
    for changed in ('missing', 'extra'):
        invalid = deepcopy(owner)
        item = invalid['execution_capability']
        if changed == 'missing':
            item['gate_sources'].pop('configuration/installation.py')
        else:
            item['gate_sources']['unexpected.py'] = '0' * 64
        assert protocol.owner_record(invalid) == invalid
        with pytest.raises(ValueError, match='source coverage'):
            protocol.validate_sources(item)
        path = tmp_path / ('current-' + changed + '.json')
        path.write_text(json.dumps(invalid))
        assert protocol.owner_active(path, invalid) is False
    stale = deepcopy(cap)
    stale['gate_sources']['configuration/installation.py'] = '0' * 64
    assert protocol.owner_record({**owner, 'execution_capability': stale})['execution_capability'] == stale
    with pytest.raises(ValueError, match='gate source changed'):
        protocol.validate_sources(stale)


def test_capability_birth_does_not_accept_a_descriptor_changed_after_validation(
        prepared_training_installation, tmp_path, monkeypatch):
    import shutil

    import ergora.experiments.execution_records as protocol

    source, _ = prepared_training_installation
    root = tmp_path / 'racing-descriptor'
    shutil.copytree(source, root)
    original = native_resources.validate_installation

    def validate(installation, **kwargs):
        result = original(installation, **kwargs)
        with (root / 'ergora-native-runtime.json').open('ab') as stream:
            stream.write(b'\n')
        return result

    monkeypatch.setattr(native_resources, 'validate_installation', validate)
    with pytest.raises(ValueError, match='training installation descriptor'):
        protocol.source_capability(root, {'original': 'ready'})


@pytest.mark.parametrize('changed', ['missing-descriptor', 'formatted-descriptor', 'truncated-descriptor', 'oversized-descriptor',
                                    'linked-descriptor', 'fifo-descriptor', 'comparator'])
def test_native_source_identity_cannot_fall_back_or_accept_an_unverified_file(prepared_training_installation, tmp_path, changed):
    import shutil

    source, _ = prepared_training_installation
    root = tmp_path / 'changed-source'
    shutil.copytree(source, root)
    descriptor = root / 'ergora-native-runtime.json'
    if changed == 'missing-descriptor':
        descriptor.unlink()
    elif changed == 'formatted-descriptor':
        descriptor.write_text(json.dumps(json.loads(descriptor.read_bytes())))
    elif changed == 'truncated-descriptor':
        descriptor.write_bytes(descriptor.read_bytes()[:100])
    elif changed == 'oversized-descriptor':
        with descriptor.open('ab') as stream:
            stream.write(b' ' * 65_537)
    elif changed == 'linked-descriptor':
        descriptor.unlink()
        descriptor.symlink_to(source / 'ergora-native-runtime.json')
    elif changed == 'fifo-descriptor':
        descriptor.unlink()
        os.mkfifo(descriptor)
    else:
        (root / 'compare_runs.py').write_bytes(b'changed')
    with pytest.raises((OSError, ValueError)):
        native_resources.validate_installation(root, training=True)
