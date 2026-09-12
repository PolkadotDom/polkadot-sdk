"""Small shared helpers for retaining one qualification command and its result.

Commands run synchronously with output streamed to an exclusive log file. Parsing
uses one line at a time; callers decide whether exit codes and test counts pass.
"""
import hashlib
from pathlib import Path
import re
import subprocess
import time


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def capture_command(name, command, *, cwd, env, log):
    """Execute exactly one supplied argv, retaining failure output and test counts."""
    log = Path(log)
    started = time.monotonic()
    with log.open("x") as stream:
        result = subprocess.run(command, cwd=cwd, env=env, stdout=stream,
                                stderr=subprocess.STDOUT)
    record = {"name": name, "argv": [str(value) for value in command],
              "cwd": str(cwd), "exit_code": result.returncode,
              "seconds": round(time.monotonic() - started, 3), "log": str(log),
              "log_sha256": sha256(log), "SKIP_WASM_BUILD": env.get("SKIP_WASM_BUILD")}
    totals = [0, 0, 0]
    summary_count = 0
    with log.open(errors="replace") as stream:
        for line in stream:
            match = re.search(r"test result: (?:ok|FAILED)\. (\d+) passed; (\d+) failed; (\d+) ignored", line)
            if match:
                summary_count += 1
                for index, value in enumerate(match.groups()):
                    totals[index] += int(value)
    if summary_count:
        record.update({"tests_passed": totals[0], "tests_failed": totals[1],
                       "tests_ignored": totals[2], "test_summary_count": summary_count})
    return record
