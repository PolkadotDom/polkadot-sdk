"""Restart only identity-checked parachain nodes; never remove database files.

Use on the dedicated generated test network with no concurrent transactions.
Replacement processes remain running; --stop-restarted safely stops them later.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import time

spec = importlib.util.spec_from_file_location('verify_network', Path(__file__).with_name('verify-network.py'))
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)
rpc, wait_for, compact = verify.rpc, verify.wait_for, verify.compact


def option(argv, name):
    for index, arg in enumerate(argv):
        if arg.startswith(name + '='):
            return arg.split('=', 1)[1]
        if arg == name and index + 1 < len(argv):
            return argv[index + 1]
    return None


def identity(pid, executable, network):
    proc = Path('/proc') / str(pid)
    try:
        if (proc / 'exe').resolve(strict=True) != executable:
            return None
        argv = (proc / 'cmdline').read_bytes().rstrip(b'\0').split(b'\0')
        argv = [os.fsdecode(word) for word in argv]
        port = option(argv, '--rpc-port')
        base = option(argv, '--base-path')
        if port not in ('9950', '9951') or base is None:
            return None
        base = Path(base).resolve(strict=True)
        if not base.is_relative_to(network) or base == network:
            return None
        # Fields following the closing comm parenthesis begin at stat field 3.
        fields = (proc / 'stat').read_text().rsplit(')', 1)[1].split()
        if fields[0] == 'Z':
            return None
        return {'pid': pid, 'start_ticks': fields[19], 'exe': str(executable),
                'base_path': str(base), 'rpc_port': int(port)}
    except (OSError, ValueError, IndexError):
        return None


def signal_exact(record, executable, network, sig):
    assert identity(record['pid'], executable, network) == record, 'Process identity changed; refusing signal'
    # pidfd keeps the signal attached to this process even if the numeric PID is reused.
    fd = os.pidfd_open(record['pid'])
    try:
        assert identity(record['pid'], executable, network) == record, 'Process identity changed; refusing signal'
        signal.pidfd_send_signal(fd, sig)
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', required=True, help='Exact run directory containing network.json and network/')
    parser.add_argument('--bin-dir', default=str(Path.home() / '.cache/enomt-parachain/bin'))
    parser.add_argument('--mode', choices=['clean', 'kill'], default='clean')
    parser.add_argument('--timeout', type=int, default=900)
    parser.add_argument('--stop-restarted', action='store_true')
    args = parser.parse_args()
    run = Path(args.run).resolve(strict=True)
    network = (run / 'network').resolve(strict=True)
    assert network.is_relative_to(run), 'Network path escapes requested run'
    executable = (Path(args.bin_dir) / 'parachain-template-node').resolve(strict=True)
    manifest = run / 'restarted-processes.json'
    if args.stop_restarted:
        records = json.loads(manifest.read_text())
        for record in records:
            current = identity(record['pid'], executable, network)
            if current is not None:
                assert current == record, 'Process identity changed; refusing cleanup'
                signal_exact(record, executable, network, signal.SIGINT)
        wait_for('replacement processes stopped',
                 lambda: all(identity(item['pid'], executable, network) != item for item in records), 60)
        return

    records = [found for entry in Path('/proc').iterdir() if entry.name.isdecimal()
               if (found := identity(int(entry.name), executable, network))]
    assert sorted(item['rpc_port'] for item in records) == [9950, 9951], \
        'Expected exactly one matching collator and one follower in the requested run'
    signer = str(Path(args.bin_dir) / 'enomt-para-tx')
    encode = lambda *words: subprocess.check_output([signer, *words], text=True).strip()
    head_key = encode('relay-head-key')
    account_keys = [encode('account-key', account) for account in ('alice', 'bob')]

    def snapshot():
        relay_hash = rpc(9945, 'chain_getFinalizedHead')
        relay_number = int(rpc(9945, 'chain_getHeader', [relay_hash])['number'], 16)
        peer_hash = rpc(9946, 'chain_getFinalizedHead')
        if int(rpc(9946, 'chain_getHeader', [peer_hash])['number'], 16) < relay_number:
            return None
        assert rpc(9946, 'chain_getBlockHash', [relay_number]) == relay_hash, 'Relay finality disagreement'
        raw = rpc(9945, 'state_getStorage', [head_key, relay_hash])
        if raw is None:
            return None
        data = bytes.fromhex(raw[2:])
        length, offset = compact(data)
        header_bytes = data[offset:]
        assert len(header_bytes) == length, 'Malformed finalized HeadData'
        number, _ = compact(header_bytes, 32)
        block_hash = '0x' + hashlib.blake2b(header_bytes, digest_size=32).hexdigest()
        header = rpc(9950, 'chain_getHeader', [block_hash])
        if header is None or rpc(9951, 'chain_getHeader', [block_hash]) != header:
            return None
        accounts = [rpc(9950, 'state_getStorage', [key, block_hash]) for key in account_keys]
        assert all(value is not None for value in accounts), 'Missing test accounts'
        assert accounts == [rpc(9951, 'state_getStorage', [key, block_hash]) for key in account_keys], \
            'Follower account state disagrees'
        return {'relay_finalized_hash': relay_hash, 'relay_finalized_number': relay_number,
                'parachain_hash': block_hash, 'parachain_number': number, 'header': header,
                'accounts': accounts}

    output = run / f'restart-{args.mode}-{time.time_ns()}'
    output.mkdir()
    result = {'passed': False, 'mode': args.mode, 'original_processes': records}
    # Retain original identities even if this harness itself is interrupted during restart.
    (output / 'restart-result.json').write_text(json.dumps(result, indent=2) + '\n')
    replacements = []
    try:
        before = wait_for('agreed relay-finalized state before restart', snapshot, args.timeout)
        result['before'] = before
        launches = []
        for record in records:
            proc = Path('/proc') / str(record['pid'])
            argv = [os.fsdecode(word) for word in (proc / 'cmdline').read_bytes().rstrip(b'\0').split(b'\0')]
            environment = dict(os.fsdecode(word).split('=', 1) for word in
                               (proc / 'environ').read_bytes().rstrip(b'\0').split(b'\0') if b'=' in word)
            cwd = (proc / 'cwd').resolve(strict=True)
            assert identity(record['pid'], executable, network) == record, 'Process changed during capture'
            launches.append((record, argv, environment, cwd))
        # Finalized heads can lag already-authored candidates. Require progression
        # beyond both nodes' observed best heights, not just the finalized snapshot.
        pre_restart_best = {str(port): rpc(port, 'chain_getHeader') for port in (9950, 9951)}
        assert all(pre_restart_best.values()), 'Could not capture best headers before restart'
        minimum_new_height = max(int(header['number'], 16) for header in pre_restart_best.values()) + 1
        result['pre_restart_best_headers'] = pre_restart_best
        result['minimum_new_height'] = minimum_new_height
        (output / 'restart-result.json').write_text(json.dumps(result, indent=2) + '\n')
        for record in records:
            signal_exact(record, executable, network, signal.SIGINT if args.mode == 'clean' else signal.SIGKILL)
        wait_for('original parachain processes exited',
                 lambda: all(identity(item['pid'], executable, network) != item for item in records), 60)
        for record, argv, environment, cwd in launches:
            log = output / f"node-{record['rpc_port']}.log"
            with log.open('ab') as handle:
                process = subprocess.Popen(argv, executable=str(executable), env=environment, cwd=cwd,
                                           stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT,
                                           start_new_session=True)
            replacement = wait_for(f"replacement process {record['rpc_port']} identified",
                                   lambda: identity(process.pid, executable, network), 15)
            replacements.append(replacement)
            # Record each replacement immediately, so partial startup still permits safe cleanup.
            manifest.write_text(json.dumps(replacements, indent=2) + '\n')
        def progressed():
            after = snapshot()
            return after if after and after['parachain_number'] >= minimum_new_height else None
        after = wait_for('relay finalizes beyond both pre-restart best heights', progressed, args.timeout)
        assert after['accounts'] == before['accounts'], 'Account balance or spent nonce changed across restart'
        for port in (9950, 9951):
            assert rpc(port, 'chain_getBlockHash', [before['parachain_number']]) == before['parachain_hash'], \
                'Previously relay-finalized parachain hash changed'
            assert rpc(port, 'chain_getHeader', [before['parachain_hash']]) == before['header'], \
                'Previously finalized header lost or changed'
        for port in (9945, 9946):
            assert rpc(port, 'chain_getBlockHash', [before['relay_finalized_number']]) == before['relay_finalized_hash'], \
                'Previously finalized relay hash changed'
        result.update(passed=True, after=after, replacement_processes=replacements)
    finally:
        (output / 'restart-result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
