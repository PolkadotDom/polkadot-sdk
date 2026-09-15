"""Run the committed repository's own checks and retain a combined provenance record."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

SDK = Path(__file__).resolve().parents[2] / 'polkadot-sdk'
ROOT = Path.home() / '.cache/enomt-consolidation-20260915'
OUT = ROOT / 'qualification-02'
TARGET = Path('/mnt/enomt-upstream-build/sdk-target')
BIN = ROOT / 'para-bin'
OUT.mkdir(parents=True, exist_ok=False)
ENV = dict(os.environ, CARGO_TARGET_DIR=str(TARGET), CARGO_BUILD_JOBS='3',
           CARGO_PROFILE_DEV_DEBUG='0', CARGO_PROFILE_TEST_DEBUG='0', CARGO_INCREMENTAL='0',
           WASM_BUILD_WORKSPACE_HINT=str(SDK), PYTHONDONTWRITEBYTECODE='1', CARGO_TERM_COLOR='never')
ENV.pop('SKIP_WASM_BUILD', None)
spec = importlib.util.spec_from_file_location('provenance', SDK / 'scripts/enomt-parachain/record-build.py')
provenance = importlib.util.module_from_spec(spec)
spec.loader.exec_module(provenance)
result = {'passed': False, 'started_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'steps': []}

def save():
    (OUT / 'result.json').write_text(json.dumps(result, indent=2) + '\n')

def run(name, command):
    command = list(map(str, command))
    step = {'name': name, 'command': command, 'cwd': str(SDK), 'passed': False}
    result['steps'].append(step)
    save()
    print('RUN ' + name, flush=True)
    start = time.monotonic()
    log = OUT / (name + '.log')
    with log.open('x') as stream:
        process = subprocess.run(command, cwd=SDK, env=ENV, stdout=stream, stderr=subprocess.STDOUT)
    step.update(exit_code=process.returncode, seconds=round(time.monotonic()-start, 3), log_sha256=provenance.sha256(log))
    if process.returncode:
        save()
        raise RuntimeError(name + ' failed: ' + str(log))
    step['passed'] = True
    save()
    print('PASS ' + name, flush=True)

def read_passed(path):
    data = json.loads(path.read_text())
    if data.get('passed') is not True:
        raise RuntimeError('No passing result: ' + str(path))
    return data

PY = [sys.executable, '-B']
try:
    result['sources_before'] = [provenance.source_identity(SDK), provenance.source_identity(SDK.parent / 'enomt')]
    if any(source['changed_files_sha256'] for source in result['sources_before']):
        raise RuntimeError('Committed clean sources required')
    result['rustc'] = subprocess.check_output(['rustc', '--version'], text=True).strip()
    result['environment'] = {k: ENV[k] for k in ('CARGO_TARGET_DIR', 'CARGO_BUILD_JOBS', 'CARGO_PROFILE_DEV_DEBUG', 'CARGO_PROFILE_TEST_DEBUG', 'CARGO_INCREMENTAL', 'WASM_BUILD_WORKSPACE_HINT')}
    result['runner_sha256'] = provenance.sha256(Path(__file__))
    shutil.copy2(__file__, OUT / 'run-consolidated-qualification.py')
    run('focused', PY + ['scripts/enomt-parachain/test-focused.py', '--target', TARGET, '--out', OUT / 'focused', '--jobs', '3'])
    result['focused'] = read_passed(OUT / 'focused/result.json')
    run('full-build', ['cargo', 'build', '--locked', '-p', 'solochain-template-node', '-p', 'parachain-template-node', '-p', 'enomt-pvf-check'])
    solo_names = ('solochain-template-node', 'enomt-solo-tx', 'enomt-solo-proof', 'enomt-solo-block')
    para_names = ('parachain-template-node', 'enomt-para-tx', 'enomt-para-proof', 'enomt-pvf-check')
    names = solo_names + para_names
    result['binaries'] = {name: provenance.sha256(TARGET / 'debug' / name) for name in names}
    for name in para_names:
        shutil.copy2(TARGET / 'debug' / name, BIN / name)
    save()
    run('solo-smoke', PY + ['scripts/enomt/smoke.py', '--target', TARGET, '--out', OUT / 'solo-smoke'])
    result['solo_smoke'] = read_passed(OUT / 'solo-smoke/result.json')
    smoke = result['solo_smoke']
    if len(smoke['checks']) != 30 or any(smoke['finalized_height'] <= smoke[key] for key in ('killed_restart_best_before', 'clean_restart_best_before')):
        raise RuntimeError('Incomplete standalone smoke/restart checks')
    run('solo-replay', PY + ['scripts/enomt/replay.py', '--target', TARGET, '--source', OUT / 'solo-smoke/blocks.jsonl', '--out', OUT / 'solo-replay'])
    result['solo_replay'] = read_passed(OUT / 'solo-replay/result.json')
    if len(result['solo_replay']['checks']) != 10:
        raise RuntimeError('Incomplete standalone replay checks')
    run('parachain', PY + ['scripts/enomt-parachain/qualify-network.py', '--bin-dir', BIN, '--out', OUT / 'parachain'])
    result['parachain'] = read_passed(OUT / 'parachain/qualification-result.json')
    run('binding-tests', PY + ['scripts/enomt-parachain/test-evidence-binding.py'])
    run('qualification-tests', PY + ['scripts/enomt-parachain/test-qualification.py'])
    run('showcase-tests', PY + ['showcase/test_verify_evidence.py'])
    run('showcase-evidence', PY + ['showcase/verify-evidence.py'])
    result['sources_after'] = [provenance.source_identity(SDK), provenance.source_identity(SDK.parent / 'enomt')]
    if result['sources_before'] != result['sources_after']:
        raise RuntimeError('Source identity changed during qualification')
    if {name: provenance.sha256(TARGET / 'debug' / name) for name in names} != result['binaries']:
        raise RuntimeError('Built binary changed during qualification')
    result['passed'] = True
except BaseException as error:
    result['error'] = type(error).__name__ + ': ' + str(error)
    raise
finally:
    result['finished_utc'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    save()
    print('Evidence: ' + str(OUT / 'result.json'), flush=True)
