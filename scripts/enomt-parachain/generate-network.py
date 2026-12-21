"""Generate a native Zombienet network using stock relay and e-NOMT parachain nodes."""
import argparse
from pathlib import Path
import shlex
import time

from relay_tools import local_network_json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--bin-dir', default=str(Path.home() / '.cache/enomt-parachain/bin'))
    parser.add_argument('--out', default=str(Path.home() / ".cache/enomt-parachain/runs" / time.strftime("%Y%m%d-%H%M%S")))
    parser.add_argument('--retention', type=int, default=8)
    args = parser.parse_args()
    if args.retention < 1:
        parser.error('retention must be positive')
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    binary = Path(args.bin_dir).resolve()
    for name in ('polkadot', 'polkadot-prepare-worker', 'polkadot-execute-worker', 'parachain-template-node'):
        if not (binary / name).is_file():
            raise FileNotFoundError(binary / name)
    # Zombienet injects trailing --chain <node>/cfg/rococo-local.json itself,
    # copying the same fully patched raw relay spec used by the stock validators.
    # Do not override it with the rococo-local alias: this collator has no native
    # Rococo chain-spec constructor and must load the generated JSON instead.
    para_args = ['--database=nomt', '--sync=full', f'--state-pruning={args.retention}',
                 '--relay-chain-rpc-url=ws://127.0.0.1:9945', '--log=basic-authorship=debug',
                 '--blocks-pruning=archive', '--no-hardware-benchmarks', '--no-telemetry',
                 '--no-mdns', '-:--prometheus-external', '--', '--database=paritydb', '--sync=full',
                 '--no-telemetry', '--no-mdns']
    config = {
        'settings': {'timeout': 1200, 'provider': 'native', 'bootnode': False, 'isolate_env': True},
        'relaychain': {
            'chain': 'rococo-local', 'default_command': str(binary / 'polkadot'),
            # Validate both forms before Zombienet can spawn a relay validator.
            'chain_spec_command': shlex.join([
                'python3', '-B', str(Path(__file__).resolve().with_name('relay_tools.py')),
                str(binary), '{{chainName}}',
            ]),
            # genCmd adds --no-telemetry and --no-mdns for relay nodes itself.
            'default_args': ['--database=paritydb', '--sync=full', '-:--prometheus-external',
                             '-:--insecure-validator-i-know-what-i-do'],
            'nodes': [
                {'name': 'alice', 'validator': True, 'rpc_port': 9945, 'ws_port': 9945, 'p2p_port': 30341},
                {'name': 'bob', 'validator': True, 'rpc_port': 9946, 'ws_port': 9946, 'p2p_port': 30342},
            ],
        },
        'parachains': [{
            'id': 1000, 'chain': 'local', 'add_to_genesis': True, 'cumulus_based': True,
            'default_args': para_args,
            'collators': [
                {'name': 'alice', 'validator': True, 'command': str(binary / 'parachain-template-node'),
                 'rpc_port': 9950, 'ws_port': 9950, 'p2p_port': 30343, 'keystore_key_types': ['aura_sr'],
                 'env': [{'name': 'ENOMT_POV_EXPORT_DIR', 'value': str(out / 'povs')}]},
                {'name': 'follower', 'validator': False, 'command': str(binary / 'parachain-template-node'),
                 'rpc_port': 9951, 'ws_port': 9951, 'p2p_port': 30344},
            ],
        }],
        'hrmp_channels': [],
    }
    path = out / 'network.json'
    path.write_text(local_network_json(config))
    print(path)


if __name__ == '__main__':
    main()
