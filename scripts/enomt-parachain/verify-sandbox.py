"""Run the pinned relay worker's isolated Linux security-capability checks."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bin-dir', default=str(Path.home() / '.cache/enomt-parachain/bin'))
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    output = Path(args.out).resolve()
    output.mkdir(parents=True, exist_ok=True)
    worker = str((Path(args.bin_dir) / 'polkadot-prepare-worker').resolve(strict=True))
    checks = []
    with tempfile.TemporaryDirectory(prefix='sandbox-probe-', dir=output) as cache:
        for flag, extra in [
            ('--check-can-enable-landlock', []),
            ('--check-can-enable-seccomp', []),
            ('--check-can-unshare-user-namespace-and-change-root', [cache]),
            ('--check-can-do-secure-clone', []),
        ]:
            completed = subprocess.run([worker, flag, *extra], env={}, capture_output=True, text=True, timeout=30)
            checks.append({'check': flag, 'exit_code': completed.returncode,
                           'stdout': completed.stdout, 'stderr': completed.stderr})
            print(f'{flag}: exit {completed.returncode}', flush=True)
    result = {'all_capabilities_passed': all(item['exit_code'] == 0 for item in checks), 'checks': checks}
    (output / 'sandbox-result.json').write_text(json.dumps(result, indent=2) + '\n')
    if not result['all_capabilities_passed']:
        raise SystemExit('Some optional or mandatory capabilities failed; inspect sandbox-result.json before qualifying the host')


if __name__ == '__main__':
    main()
