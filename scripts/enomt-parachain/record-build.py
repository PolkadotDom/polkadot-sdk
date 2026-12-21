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
    # Include staged changes too: qualification can run before an upstream merge
    # is committed, and ls-files -m alone compares only against the index.
    changed = set(git('diff', '--name-only', '-z', 'HEAD', '--').decode().split('\0'))
    changed.update(git('ls-files', '-z', '-o', '--exclude-standard').decode().split('\0'))
    changed.discard('')
    files = {}
    for name in sorted(changed):
        path = repository / name
        files[name] = sha256(path) if path.is_file() else 'deleted'
    merge_head = repository / git('rev-parse', '--git-path', 'MERGE_HEAD').decode().strip()
    return {'directory': str(repository), 'commit': git('rev-parse', 'HEAD').decode().strip(),
            'branch': git('branch', '--show-current').decode().strip(),
            'index_tree': git('write-tree').decode().strip(),
            'merge_parents': merge_head.read_text().splitlines() if merge_head.exists() else [],
            'changed_files_sha256': files}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bin-dir', default=str(Path.home() / '.cache/enomt-parachain/bin'))
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    output = Path(args.out)
    if output.exists():
        raise FileExistsError(output)
    sdk = Path(__file__).resolve().parents[2]
    binaries = Path(args.bin_dir).resolve()
    names = ('zombienet', 'polkadot', 'polkadot-prepare-worker', 'polkadot-execute-worker',
             'parachain-template-node', 'enomt-para-tx', 'enomt-pvf-check', 'enomt-para-proof',
             'enomt-relay-proof')
    record = {'created_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
              'platform': platform.platform(),
              'rustc': subprocess.check_output(['rustc', '--version'], text=True).strip(),
              'repositories': [source_identity(sdk), source_identity(sdk.parent / 'enomt')],
              'binaries_sha256': {name: sha256(binaries / name) for name in names},
              'cargo_lock_sha256': sha256(sdk / 'Cargo.lock')}
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('x') as destination:
        json.dump(record, destination, indent=2)
        destination.write('\n')
    print(output)


if __name__ == '__main__':
    main()
