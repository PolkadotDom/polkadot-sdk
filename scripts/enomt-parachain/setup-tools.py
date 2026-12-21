"""Install pinned official Linux tools for the local network, checking their SHA-256."""
import argparse
import json
from pathlib import Path
import os
import urllib.request

from relay_tools import DEFAULT_RELEASE, RELEASES, identify_relay, sha256


def tools_for(release):
    base = f'https://github.com/paritytech/polkadot-sdk/releases/download/polkadot-{release}/'
    tools = {name: (base + name, digest) for name, digest in RELEASES[release].items()}
    tools['zombienet'] = (
        'https://github.com/paritytech/zombienet/releases/download/v1.3.138/zombienet-linux-x64',
        '07f793dfabd012d7908581f9ff558e9a59a8eaf0d2a283a3831ce2fad0c8bbee',
    )
    return tools


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--bin-dir', type=Path, default=Path(str(Path.home() / '.cache/enomt-parachain/bin')))
    parser.add_argument('--relay-release', choices=RELEASES,
                        help=f'Default to the existing pinned relay or {DEFAULT_RELEASE} if absent')
    args = parser.parse_args()
    args.bin_dir.mkdir(parents=True, exist_ok=True)
    relay = args.bin_dir / 'polkadot'
    release = args.relay_release or (
        identify_relay(sha256(relay)) if relay.exists() else DEFAULT_RELEASE
    )
    print(f'Using Polkadot {release}', flush=True)
    evidence = []
    for name, (url, expected) in tools_for(release).items():
        destination = args.bin_dir / name
        if not destination.exists():
            temporary = destination.with_suffix('.download')
            with urllib.request.urlopen(url, timeout=60) as response, temporary.open('xb') as output:
                total = 0
                while chunk := response.read(1024 * 1024):
                    total += len(chunk)
                    if total > 300 * 1024 * 1024:
                        raise ValueError(f'{name} exceeds expected tool size bound')
                    output.write(chunk)
            if sha256(temporary) != expected:
                raise ValueError(f'{name} checksum mismatch; downloaded file retained for inspection')
            temporary.rename(destination)
        if sha256(destination) != expected:
            raise ValueError(f'{destination} differs from the pinned tool; refusing to replace it')
        os.chmod(destination, 0o755)
        evidence.append({'name': name, 'url': url, 'sha256': expected})
        print(f'Verified {name}', flush=True)
    (args.bin_dir.parent / 'tools-manifest.json').write_text(json.dumps(evidence, indent=2) + '\n')


if __name__ == '__main__':
    main()
