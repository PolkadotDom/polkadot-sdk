"""Require invalid parachain storage/sync configurations to fail their explicit guard."""
import argparse
import json
from pathlib import Path
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bin-dir', default=str(Path.home() / '.cache/enomt-parachain/bin'))
    parser.add_argument('--out', required=True)
    parser.add_argument('--relay-spec', help='Existing stock relay JSON spec; otherwise export one with the pinned relay binary')
    args = parser.parse_args()
    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)
    node = str(Path(args.bin_dir) / 'parachain-template-node')
    if args.relay_spec:
        relay_spec = Path(args.relay_spec).resolve(strict=True)
    else:
        relay_spec = (output / 'relay-cli.json').resolve()
        with relay_spec.open('w') as handle:
            subprocess.run([str(Path(args.bin_dir) / 'polkadot'), 'build-spec', '--chain=rococo-local',
                            '--raw', '--disable-default-bootnode'], stdout=handle, check=True, timeout=60)
    # These guards run before client creation, relay connection or network startup.
    common = [node, '--chain=local', '--tmp', '--no-hardware-benchmarks',
              '--no-telemetry', '--no-mdns', '--rpc-port=0', '--port=0',
              '--node-key=' + '05' * 32]
    defaults = {'database': 'nomt', 'sync': 'full', 'state-pruning': '8',
                'blocks-pruning': 'archive'}
    cases = [
        ('alternate-database', {'database': 'paritydb'}, 'This parachain requires --database nomt'),
        ('warp-sync', {'sync': 'warp'}, 'e-NOMT parachain requires --sync full'),
        ('archive-state', {'state-pruning': 'archive'}, 'Use constrained state pruning for e-NOMT'),
        ('pruned-block-bodies', {'blocks-pruning': '8'}, 'e-NOMT parachain requires --blocks-pruning archive'),
    ]
    result = {'passed': False, 'checks': []}
    try:
        for label, overrides, expected in cases:
            options = {**defaults, **overrides}
            command = common + [f'--{key}={value}' for key, value in options.items()]
            command += ['--', '--chain=' + str(relay_spec), '--database=paritydb']
            completed = subprocess.run(command, capture_output=True, text=True, timeout=60)
            combined = completed.stdout + completed.stderr
            (output / f'{label}.log').write_text(combined)
            assert completed.returncode != 0 and expected in combined, \
                f'{label} did not fail the intended service guard; inspect its log'
            assert 'Running JSON-RPC server' not in combined and 'Local node identity' not in combined, \
                f'{label} started node services before rejection'
            result['checks'].append({'case': label, 'exit_code': completed.returncode, 'guard': expected})
            print(f'PASS {label}: {expected}', flush=True)
        result['passed'] = True
    finally:
        (output / 'cli-result.json').write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    main()
