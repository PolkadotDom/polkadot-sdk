#!/usr/bin/env python3
"""Offline Cargo cache probe; only creates/removes its own tiny temporary trees."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

MANIFEST = '''[package]
name = "enomt-cargo-cache-probe"
version = "0.0.0"
edition = "2021"
build = "build.rs"
[workspace]
'''
BUILD_SCRIPT = '''use std::{env, fs, path::PathBuf};
fn main() {
    println!("cargo:rerun-if-changed=build.rs");
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    let marker = out.join("build-script-count.txt");
    let count: u64 = fs::read_to_string(&marker).ok()
        .and_then(|v| v.parse().ok()).unwrap_or(0);
    fs::write(&marker, (count + 1).to_string()).unwrap();
    fs::write(out.join("generated.rs"), "pub const GENERATED: u32 = 42;\\n").unwrap();
}
'''
LIBRARY = '''include!(concat!(env!("OUT_DIR"), "/generated.rs"));
pub fn value() -> u32 { GENERATED }
'''


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def remove_owned(path, parent):
    if path.resolve().parent != parent.resolve() or path.is_symlink():
        raise RuntimeError("Refusing to remove a path outside the fresh probe scope")
    shutil.rmtree(path)


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--native-parent", type=Path, required=True)
parser.add_argument("--drvfs-parent", type=Path)
parser.add_argument("--output", type=Path, required=True)
args = parser.parse_args()
output = args.output.resolve()
if output.exists():
    raise RuntimeError("Refusing to overwrite existing probe evidence")
output.parent.mkdir(parents=True, exist_ok=True)
source = Path(tempfile.mkdtemp(prefix="cargo-cache-source-", dir=output.parent)).resolve()
try:
    (source / "src").mkdir()
    (source / "Cargo.toml").write_text(MANIFEST)
    (source / "build.rs").write_text(BUILD_SCRIPT)
    (source / "src/lib.rs").write_text(LIBRARY)
    initial_hashes = {name: sha(source / name) for name in ("Cargo.toml", "build.rs", "src/lib.rs")}
    # Separate natural source creation from the first build's whole second.
    time.sleep(1.1)
    results = {"schema": 1, "observed_utc": datetime.now(timezone.utc).isoformat(),
               "cargo": subprocess.check_output(["cargo", "--version"], text=True).strip(),
               "rustc": subprocess.check_output(["rustc", "--version"], text=True).strip(),
               "source_hashes": initial_hashes, "runs": []}
    parents = [("native", args.native_parent)]
    if args.drvfs_parent:
        parents.append(("drvfs", args.drvfs_parent))
    for label, parent in parents:
        parent = parent.resolve(strict=True)
        target = Path(tempfile.mkdtemp(prefix="cargo-cache-target-", dir=parent)).resolve()
        try:
            env = dict(os.environ, CARGO_TARGET_DIR=str(target), CARGO_BUILD_JOBS="1",
                       CARGO_INCREMENTAL="0", CARGO_PROFILE_DEV_DEBUG="0",
                       CARGO_LOG="cargo::core::compiler::fingerprint=trace")
            command = ["cargo", "build", "--offline", "--manifest-path", str(source / "Cargo.toml"),
                       "--target-dir", str(target), "--jobs", "1", "--verbose", "--verbose"]
            record = {"filesystem": label, "target": str(target),
                      "mount": subprocess.check_output(["findmnt", "-T", str(target), "-n", "-o", "TARGET,FSTYPE"], text=True).strip(),
                      "command": command, "builds": []}
            for attempt in (1, 2):
                log_path = output.with_name(output.stem + f"-{label}-{attempt}.log")
                if log_path.exists():
                    raise RuntimeError("Refusing to overwrite existing fingerprint logs")
                started = time.monotonic()
                completed = subprocess.run(command, cwd=source, env=env, capture_output=True, text=True)
                log = completed.stdout + completed.stderr
                log_path.write_text(log)
                counts = list(target.glob("debug/build/*/out/build-script-count.txt"))
                generated = list(target.glob("debug/build/*/out/generated.rs"))
                fingerprint_files = list(target.glob("debug/.fingerprint/*/dep-lib-*"))
                record["builds"].append({"attempt": attempt, "exit_code": completed.returncode,
                    "seconds": round(time.monotonic() - started, 3), "log": log_path.name,
                    "fresh": "Fresh enomt-cargo-cache-probe" in log,
                    "compiling": "Compiling enomt-cargo-cache-probe" in log,
                    "rustc_invocations": sum("Running `" in line and "rustc --crate-name " in line for line in log.splitlines()),
                    "build_script_counts": [int(p.read_text()) for p in counts],
                    "generated_mtime_ns": [p.stat().st_mtime_ns for p in generated],
                    "library_dep_mtime_ns": [p.stat().st_mtime_ns for p in fingerprint_files]})
                if completed.returncode:
                    raise RuntimeError(f"{label} build {attempt} failed; see {log_path}")
                time.sleep(1.1)
            record["target_bytes"] = sum(p.stat().st_size for p in target.rglob("*") if p.is_file())
            if record["target_bytes"] > 25 * 1024 * 1024:
                raise RuntimeError("Tiny fixture exceeded its 25 MiB target budget")
            record["sources_unchanged"] = initial_hashes == {name: sha(source / name) for name in initial_hashes}
            results["runs"].append(record)
        finally:
            remove_owned(target, parent)
    native = results["runs"][0]
    repeat = native["builds"][1]
    results["native_cache_passed"] = (repeat["fresh"] and not repeat["compiling"]
        and repeat["rustc_invocations"] == 0 and repeat["build_script_counts"] == [1]
        and native["sources_unchanged"])
    results["all_fresh_probe_directories_removed"] = True
    output.write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results, indent=2))
    if not results["native_cache_passed"]:
        raise RuntimeError("Native repeat build was not entirely Fresh")
finally:
    remove_owned(source, output.parent)
