"""Stop one generated network after checking launcher and node process identities."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

spec = importlib.util.spec_from_file_location('restart_network', Path(__file__).with_name('restart-network.py'))
restart = importlib.util.module_from_spec(spec)
spec.loader.exec_module(restart)


def process_info(pid):
    proc = Path('/proc') / str(pid)
    try:
        fields = (proc / 'stat').read_text().rsplit(')', 1)[1].split()
        if fields[0] == 'Z':
            return None
        executable = (proc / 'exe').resolve(strict=True)
        command = (proc / 'cmdline').read_bytes()
        return {'pid': pid, 'start_ticks': fields[19], 'exe': str(executable),
                'argv_hash': hashlib.sha256(command).hexdigest()}, \
            [os.fsdecode(word) for word in command.rstrip(b'\0').split(b'\0')]
    except (OSError, ValueError, IndexError):
        return None


def launcher_identity(pid, executable, config):
    info = process_info(pid)
    if info is None:
        return None
    record, argv = info
    if record['exe'] != str(executable):
        return None
    try:
        index = argv.index('spawn')
        if Path(argv[index + 1]).resolve(strict=True) != config:
            return None
    except (ValueError, IndexError, OSError):
        return None
    return record


def matching_nodes(executables, network):
    found = []
    for entry in Path('/proc').iterdir():
        if not entry.name.isdecimal():
            continue
        info = process_info(int(entry.name))
        if info is None:
            continue
        record, argv = info
        if record['exe'] not in executables:
            continue
        base = restart.option(argv, '--base-path')
        if base is None:
            continue
        try:
            resolved = Path(base).resolve(strict=True)
        except OSError:
            continue
        if resolved.is_relative_to(network):
            found.append({**record, 'base_path': str(resolved)})
    return found


def check_stale_original_pids(run):
    # Native Zombienet stores numeric PIDs, including nodes replaced externally.
    # Do not ask it to clean up if one of those old PIDs now names another process.
    for evidence in run.glob('restart-*/restart-result.json'):
        for old in json.loads(evidence.read_text()).get('original_processes', []):
            info = process_info(old['pid'])
            if info is not None:
                current, _ = info
                assert current['start_ticks'] == old['start_ticks'] and current['exe'] == old['exe'], \
                    f"Original PID {old['pid']} was reused; refusing Zombienet's numeric-PID cleanup"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', required=True)
    parser.add_argument('--bin-dir', default=str(Path.home() / '.cache/enomt-parachain/bin'))
    parser.add_argument('--timeout', type=int, default=60)
    args = parser.parse_args()
    run = Path(args.run).resolve(strict=True)
    config = (run / 'network.json').resolve(strict=True)
    network = (run / 'network').resolve(strict=True)
    assert config.is_relative_to(run) and network.is_relative_to(run), 'Run paths escape requested directory'
    binary = Path(args.bin_dir).resolve(strict=True)
    launcher_exe = (binary / 'zombienet').resolve(strict=True)
    node_exes = {str((binary / name).resolve(strict=True))
                 for name in ('polkadot', 'parachain-template-node')}
    result = {'passed': False, 'run': str(run)}
    try:
        launchers = [match for entry in Path('/proc').iterdir() if entry.name.isdecimal()
                     if (match := launcher_identity(int(entry.name), launcher_exe, config))]
        assert len(launchers) == 1, \
            f'Expected exactly one pinned Zombienet launcher for {config}; found {len(launchers)}. No launcher signal sent.'
        launcher = launchers[0]
        result['launcher'] = launcher
        check_stale_original_pids(run)
        if (run / 'restarted-processes.json').is_file():
            subprocess.run([sys.executable, str(Path(__file__).with_name('restart-network.py')),
                            '--run', str(run), '--bin-dir', str(binary), '--stop-restarted'], check=True)
        # Recheck after replacement shutdown and bind the signal to the actual process.
        check_stale_original_pids(run)
        fd = os.pidfd_open(launcher['pid'])
        try:
            assert launcher_identity(launcher['pid'], launcher_exe, config) == launcher, \
                'Launcher identity changed; refusing signal'
            signal.pidfd_send_signal(fd, signal.SIGINT)
        finally:
            os.close(fd)
        restart.wait_for('Zombienet launcher exited',
                         lambda: launcher_identity(launcher['pid'], launcher_exe, config) != launcher,
                         args.timeout)
        restart.wait_for('all relay and parachain nodes in this run stopped',
                         lambda: not matching_nodes(node_exes, network), args.timeout)
        result['passed'] = True
    except Exception as error:
        result['error'] = str(error)
        result['remaining_nodes'] = matching_nodes(node_exes, network)
        raise
    finally:
        (run / 'stop-result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
