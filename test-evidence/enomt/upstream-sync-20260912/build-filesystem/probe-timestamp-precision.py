"""Compare natural file mtimes with explicit os.utime(ns=...) on WSL filesystems.

Creates and removes only its own tiny temporary directory under each supplied
directory. Does not inspect or modify Cargo artifacts. Run with Python on WSL.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile


def probe(directory):
    base = Path(directory).resolve(strict=True)
    if not base.is_dir():
        raise ValueError(f"Not a directory: {base}")
    mount = subprocess.run(
        ["findmnt", "-T", str(base), "-n", "-o", "TARGET,FSTYPE,OPTIONS"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    with tempfile.TemporaryDirectory(prefix="enomt-mtime-probe-", dir=base) as temporary:
        path = Path(temporary) / "timestamp.txt"
        with path.open("xb") as stream:
            stream.write(b"probe\n")
            stream.flush()
            os.fsync(stream.fileno())
        natural = path.stat().st_mtime_ns
        samples = []
        for fraction in (1, 123456700, 123456789, 500000000, 999999999):
            requested = 1789219296 * 1_000_000_000 + fraction
            os.utime(path, ns=(requested, requested), follow_symlinks=False)
            observed = path.stat().st_mtime_ns
            samples.append({
                "requested_ns": requested,
                "observed_ns": observed,
                "difference_ns": observed - requested,
                "exact": observed == requested,
                "observed_fraction_ns": observed % 1_000_000_000,
            })
    return {
        "directory": str(base),
        "mount": mount,
        "natural_write_mtime_ns": natural,
        "natural_write_fraction_ns": natural % 1_000_000_000,
        "utime_samples": samples,
        "all_explicit_samples_preserved": all(sample["exact"] for sample in samples),
        "all_explicit_samples_have_zero_fraction": all(
            sample["observed_fraction_ns"] == 0 for sample in samples
        ),
        "temporary_files_removed": True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", action="append", required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = {
        "schema": 1,
        "platform": platform.platform(),
        "python": platform.python_version(),
        "filesystems": [probe(directory) for directory in args.directory],
    }
    encoded = json.dumps(result, indent=2) + "\n"
    if args.output:
        with args.output.open("x") as stream:
            stream.write(encoded)
    print(encoded, end="")


if __name__ == "__main__":
    main()
