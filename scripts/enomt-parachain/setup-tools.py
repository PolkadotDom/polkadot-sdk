"""Install pinned official Linux tools for the local network, checking their SHA-256."""
import argparse
import hashlib
import json
from pathlib import Path
import os
import urllib.request

RELEASE = 'https://github.com/paritytech/polkadot-sdk/releases/download/polkadot-stable2512/'
TOOLS = {
    'polkadot': (RELEASE + 'polkadot', '2bb4d5c8af2375c1713808cf9b11b4d52df6d0a30ff96733a7226578a459fe50'),
    'polkadot-prepare-worker': (RELEASE + 'polkadot-prepare-worker', 'b063212ae35bae1d641709a69c27084a300e0c91607a59624b0987e67e4955da'),
    'polkadot-execute-worker': (RELEASE + 'polkadot-execute-worker', 'd31e2e20cfc3b7e6ef27c1ebfc331864b52b57324bc5aadf636bb367eef65a65'),
    'zombienet': ('https://github.com/paritytech/zombienet/releases/download/v1.3.138/zombienet-linux-x64', '07f793dfabd012d7908581f9ff558e9a59a8eaf0d2a283a3831ce2fad0c8bbee'),
}


def digest(path):
    result = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--bin-dir', type=Path, default=Path(str(Path.home() / '.cache/enomt-parachain/bin')))
    args = parser.parse_args()
    args.bin_dir.mkdir(parents=True, exist_ok=True)
    evidence = []
    for name, (url, expected) in TOOLS.items():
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
            if digest(temporary) != expected:
                raise ValueError(f'{name} checksum mismatch; downloaded file retained for inspection')
            temporary.rename(destination)
        if digest(destination) != expected:
            raise ValueError(f'{destination} differs from the pinned tool; refusing to replace it')
        os.chmod(destination, 0o755)
        evidence.append({'name': name, 'url': url, 'sha256': expected})
        print(f'Verified {name}', flush=True)
    (args.bin_dir.parent / 'tools-manifest.json').write_text(json.dumps(evidence, indent=2) + '\n')


if __name__ == '__main__':
    main()
