"""Record the exact local source and executable identities used in a network run."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import time


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def source_identity(repository):
    def git(*args):
        return subprocess.check_output(['git', '-c', 'core.autocrlf=input',
                                        '-c', 'core.safecrlf=false', '-C', str(repository), *args])
    changed = set(git('ls-files', '-z', '-m', '-o', '--exclude-standard').decode().split('\0')) - {''}
    files = {}
    for name in sorted(changed):
        path = repository / name
        files[name] = sha256(path) if path.is_file() else 'deleted'
    return {'directory': str(repository), 'commit': git('rev-parse', 'HEAD').decode().strip(),
            'branch': git('branch', '--show-current').decode().strip(), 'changed_files_sha256': files}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bin-dir', default='/mnt/d/CodexBuilds/enomt-parachain/bin')
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    output = Path(args.out)
    if output.exists():
        raise FileExistsError(output)
    sdk = Path(__file__).resolve().parents[2]
    binaries = Path(args.bin_dir).resolve()
    names = ('zombienet', 'polkadot', 'polkadot-prepare-worker', 'polkadot-execute-worker',
             'parachain-template-node', 'enomt-para-tx', 'enomt-pvf-check', 'enomt-para-proof')
    record = {'created_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
              'platform': platform.platform(),
              'rustc': subprocess.check_output(['rustc', '--version'], text=True).strip(),
              'repositories': [source_identity(sdk), source_identity(sdk.parent / 'enomt-para-db')],
              'binaries_sha256': {name: sha256(binaries / name) for name in names},
              'cargo_lock_sha256': sha256(sdk / 'Cargo.lock')}
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('x') as destination:
        json.dump(record, destination, indent=2)
        destination.write('\n')
    print(output)


if __name__ == '__main__':
    main()
