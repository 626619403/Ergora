import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import ergora.agents.invocation as agents
import ergora.agents.runs as agent_runs
import ergora.configuration.projects as projects
import ergora.development.native as development_native
import ergora.improvement.evaluation as evaluation
import ergora.improvement.kernel as kernel
import ergora.native.resources as native_resources
import ergora.operations.tools as tools
from ergora.storage.state import State

pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Native Windows contracts')


def test_windows_default_data_and_explicit_home(tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    monkeypatch.delenv('ERGORA_HOME', raising=False)
    assert State().root == tmp_path / 'Ergora/data'
    monkeypatch.setenv('ERGORA_HOME', str(tmp_path / 'custom'))
    assert State().root == tmp_path / 'custom'


def test_linux_only_tools_and_reference_fail_with_wsl_guidance(tmp_path):
    repo = tmp_path / 'repo'
    subprocess.run(['git', 'init', str(repo)], check=True, capture_output=True)
    state = State(tmp_path / 'data')
    projects.create(state, 'demo', repo)
    projects.bind(state, 'demo', 'implementer', {'tool': 'mini-swe-agent', 'python': sys.executable, 'model': 'provider/model'}, 1)
    projects.bind(state, 'demo', 'kernel', {'tool': 'forgekernel', 'python': sys.executable, 'checkout': str(repo), 'task': str(repo)}, 2)
    checks = {item['layer']: item for item in tools.doctor(state, 'demo')['checks']}
    assert not checks['implementer']['installed'] and 'WSL2' in checks['implementer']['platform_note']
    assert not checks['kernel']['installed'] and 'WSL2' in checks['kernel']['reason']
    run = agent_runs.run_agent(state, 'demo', 'implementer', 'fixture')
    assert run['status'] == 'failed' and 'WSL2' in run['error']
    with pytest.raises(ValueError, match='WSL2'):
        kernel.create(state, 'demo')
    with pytest.raises(ValueError, match='WSL2'):
        development_native.executor(repo, state.root)
    assert not kernel.listing(state, 'demo')


def test_legacy_codepage_does_not_change_unicode_memory_and_skill_files(tmp_path):
    root = tmp_path / '中文 profile'
    root.mkdir()
    repo = root / 'repo'
    subprocess.run(['git', 'init', str(repo)], check=True, capture_output=True)
    script = '''import json,sys
from pathlib import Path
import ergora.configuration.projects as projects
import ergora.improvement.memory as memory
import ergora.definitions.skills as skill_assets
import ergora.operations.tools as tools
import ergora.agents.runs as agent_runs
from ergora.storage.state import State
root=Path(sys.argv[1]);state=State(root/'data')
projects.create(state,'demo',root/'repo')
memory.save(state,'demo','中文长期记忆',{'uri':'manual:中文','revision':'v1'})
bundle=root/'test-skill';bundle.mkdir()
(bundle/'SKILL.md').write_text('---\\nname: test-skill\\ndescription: 中文技能\\n---\\n中文操作说明\\n',encoding='utf-8')
item=skill_assets.import_bundle(state,'demo',bundle)
projects.bind(state,'demo','reviewer',{'tool':'command','argv':[sys.executable,'-c','import sys;print(sys.stdin.read())']},1)
run=agent_runs.run_agent(state,'demo','reviewer','中文提示',skill_names=['test-skill'])
assert run['status']=='succeeded',run
assert '中文操作说明' in Path(run['output'],'stdout.txt').read_text(encoding='utf-8')
assert memory.search(state,'demo','中文')['results'][0]['text']=='中文长期记忆'
print(json.dumps({'digest':skill_assets.get(state,'demo',item['digest'])['digest']}))
'''
    env = dict(os.environ, PYTHONUTF8='0', PYTHONIOENCODING='utf-8')
    result = subprocess.run([sys.executable, '-c', script, str(root)], env=env, capture_output=True,
                            text=True, encoding='utf-8', timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(json.loads(result.stdout)['digest']) == 64


def test_container_override_cannot_disable_native_windows_sandbox(tmp_path):
    with pytest.raises(ValueError, match='native Codex sandbox'):
        agents.invoke({'tool': 'codex', 'sandbox': 'current-container'}, 'implementer', 'fixture',
                      tmp_path, tmp_path / 'output', 5)


def test_windows_evaluator_uses_project_relative_native_executable(tmp_path):
    repo = tmp_path / 'repo'
    subprocess.run(['git', 'init', str(repo)], check=True, capture_output=True)
    program = repo / 'tools/scorer.exe'
    program.parent.mkdir()
    shutil.copyfile(sys.executable, program)
    state = State(tmp_path / 'data')
    projects.create(state, 'demo', repo)
    manifest = {'schema_version': 1, 'evaluator_argv': ['.\\tools\\scorer'], 'evaluator_files': [],
                'timeout_seconds': 5, 'minimum_gain': 0.1, 'max_reported_cost': 1,
                'cases': [{'id': split, 'split': split, 'input': split}
                          for split in ('train', 'validation', 'holdout')]}
    registered = evaluation.register(state, 'demo', manifest)
    assert Path(registered['manifest']['evaluator_argv'][0]) == program
    batch = repo / 'tools/scorer.cmd'
    batch.write_text('@echo unexpected', encoding='ascii')
    with pytest.raises(ValueError, match='batch launchers'):
        evaluation.register(state, 'demo', {**manifest, 'evaluator_argv': [str(batch)]})


def test_native_workflow_compilation_conversion_and_immutable_export(tmp_path):
    example = native_resources.ROOT / 'platform/upstream/platform/task-types/repository-governance/examples/request.json'
    request = json.loads(example.read_text(encoding='utf-8'))
    request['input']['goal'] = '整理中文项目'
    source = tmp_path / 'request.json'
    source.write_text(json.dumps(request, ensure_ascii=False), encoding='utf-8')
    base = [sys.executable, '-m', 'ergora', 'workflow']

    def call(*arguments, ok=True):
        result = subprocess.run([*base, *map(str, arguments)], cwd=tmp_path, capture_output=True,
                                text=True, encoding='utf-8', timeout=15)
        assert (result.returncode == 0) == ok, result.stdout + result.stderr
        return result

    converted = tmp_path / 'converted'
    call('convert-request', '--request', source, '--out-dir', converted)
    compiled = converted / 'compiled.json'
    call('validate', compiled)
    package = native_resources.ROOT / 'platform/upstream/platform/portable/packages/repository-governance/manifest.json'
    call('compile', '--task', converted / 'task.json', '--package', package,
         '--policy', converted / 'policy.json', '--binding', converted / 'binding.json', '--out', compiled)
    exported = tmp_path / 'export.json'
    for _ in range(2):
        call('export-request', '--compiled', compiled, '--out', exported)
    assert json.loads(exported.read_text(encoding='utf-8')) == request
    exported.write_text('{}', encoding='utf-8')
    assert 'Immutable publication conflicts' in call('export-request', '--compiled', compiled, '--out', exported, ok=False).stderr
    linked = tmp_path / 'linked'
    # Junctions need no Developer Mode or administrator rights.
    subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(linked), str(converted)],
                   check=True, capture_output=True)
    try:
        assert 'reparsed' in call('validate', linked / 'compiled.json', ok=False).stderr
    finally:
        linked.rmdir()
    oversized = tmp_path / 'oversized.json'
    oversized.write_bytes(b' ' * 1_048_577)
    assert 'size limit' in call('validate', oversized, ok=False).stderr
