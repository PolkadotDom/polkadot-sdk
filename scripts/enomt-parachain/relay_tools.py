"""Official Linux x86-64 relay tool pins and matching local chain-spec CLI."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'enomt'))
from qualification_support import sha256

DEFAULT_RELEASE = 'stable2611'
# SHA-256 sidecars from https://github.com/paritytech/polkadot-sdk/releases/tag/polkadot-<release>.
RELEASES = {
    'stable2611': {
        'polkadot': '5a37c2fd8f5183a1ce450dd972622d1eefe0d2424c86e2cfc42a84f5c7751df8',
        'polkadot-prepare-worker':
            '66f7e93a9556e2c97c00fa8aedbbba3baa50a9027024d3059b693b03821170d4',
        'polkadot-execute-worker':
            'c13404c56157f68a1c544dfe556e0e92affb597ab664237df41f590d57cd507c',
    },
    'stable2512': {
        'polkadot': '2bb4d5c8af2375c1713808cf9b11b4d52df6d0a30ff96733a7226578a459fe50',
        'polkadot-prepare-worker':
            'b063212ae35bae1d641709a69c27084a300e0c91607a59624b0987e67e4955da',
        'polkadot-execute-worker':
            'd31e2e20cfc3b7e6ef27c1ebfc331864b52b57324bc5aadf636bb367eef65a65',
    },
}


def identify_relay(digest):
    for release, pins in RELEASES.items():
        if pins['polkadot'] == digest:
            return release
    raise ValueError('Unrecognized relay binary. Use setup-tools.py in a fresh binary directory.')


def verify_relay_set(hashes):
    """Require the relay and both PVF workers to match one official release."""
    release = identify_relay(hashes['polkadot'])
    for name, expected in RELEASES[release].items():
        if hashes.get(name) != expected:
            raise ValueError(f'{name} differs from pinned {release} binary')
    return release


def chain_spec_command(binary, chain):
    relay = binary / 'polkadot'
    if identify_relay(sha256(relay)) == 'stable2512':
        return [str(relay), 'build-spec', '--chain', chain, '--disable-default-bootnode']
    return [str(relay), 'export-chain-spec', '--chain', chain]


def local_network_json(config):
    # Zombienet 1.3 renders the input as a Nunjucks template *before* parsing
    # JSON. Literal braces lose the chain name at this stage. The native provider
    # needs the placeholder intact to substitute the local alias or patched file.
    return json.dumps(config, indent=2).replace('{{chainName}}', r'\u007b\u007bchainName\u007d\u007d') + '\n'


def check_local_spec(spec, raw):
    kind = 'raw' if raw else 'runtimeGenesis'
    if (spec.get('chainType') != 'Local' or spec.get('id') != 'rococo_local_testnet'
            or spec.get('bootNodes') != [] or set(spec.get('genesis', {})) != {kind}):
        raise ValueError('Expected the local Rococo testnet without public bootnodes')


def main():
    parser = argparse.ArgumentParser(description='Export a local-only relay spec for Zombienet')
    parser.add_argument('binary', type=Path)
    parser.add_argument('chain')
    parser.add_argument('--raw', action='store_true')
    args = parser.parse_args()
    if args.raw:
        check_local_spec(json.loads(Path(args.chain).read_bytes()), False)
    elif args.chain != 'rococo-local':
        parser.error('Refusing a missing or nonlocal relay chain')
    command = chain_spec_command(args.binary, args.chain)
    if args.raw:
        command.append('--raw')
    result = subprocess.check_output(command, timeout=120)
    check_local_spec(json.loads(result), args.raw)
    sys.stdout.buffer.write(result)


if __name__ == '__main__':
    main()
