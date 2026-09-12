"""Prepare a Windows Git checkout for Linux Rust builds without changing source semantics."""
import os
from pathlib import Path
import subprocess
import tempfile
import time

root = Path(__file__).resolve().parents[2]


def git(*args):
    return subprocess.check_output(["git", "-C", str(root), *args])


def check_cargo_target_timestamps():
    configured = os.environ.get("CARGO_TARGET_DIR")
    if not configured:
        return
    target = Path(configured).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    guidance = (
        "Choose a CARGO_TARGET_DIR on a native Linux filesystem "
        "(for example, the mounted /mnt/enomt-upstream-build/sdk-target), "
        "then rerun preparation before Cargo."
    )
    # DrvFS can preserve natural write fractions while truncating explicit
    # timestamps. Cargo then repeatedly considers unchanged dependencies stale.
    # Probe only this disposable file; never alter source or Cargo artifact times.
    with tempfile.NamedTemporaryFile(prefix=".enomt-mtime-preflight-", dir=target) as probe:
        for _ in range(5):
            probe.write(b"probe\n")
            probe.flush()
            os.fsync(probe.fileno())
            before = os.stat(probe.name)
            if before.st_mtime_ns % 1_000_000_000:
                break
            time.sleep(0.01)
        else:
            raise SystemExit(f"Cargo target has no observable fractional mtime: {target}. {guidance}")
        os.utime(probe.name, ns=(before.st_atime_ns, before.st_mtime_ns))
        observed = os.stat(probe.name).st_mtime_ns
        if observed != before.st_mtime_ns:
            raise SystemExit(
                f"Cargo target timestamp precision check failed: {target}; "
                f"natural mtime {before.st_mtime_ns} ns became {observed} ns after os.utime. "
                f"This can trigger repeated Cargo rebuilds. {guidance}"
            )
    print(f"Cargo target timestamp preflight passed: {target}")


check_cargo_target_timestamps()

repaired = 0
for entry in git("ls-files", "--stage", "-z").split(b"\0"):
    if not entry.startswith(b"120000 "):
        continue
    metadata, relative = entry.split(b"\t", 1)
    path = root / os.fsdecode(relative)
    if path.is_symlink():
        continue
    target = git("cat-file", "blob", metadata.split()[1].decode()).decode()
    if not path.resolve().is_relative_to(root):
        raise RuntimeError(f"Symlink path escapes checkout: {path}")
    if not (path.parent / target).resolve().is_relative_to(root):
        raise RuntimeError(f"Symlink target escapes checkout: {path}")
    if not path.is_file() or path.read_text().rstrip("\r\n") != target:
        raise RuntimeError(f"Refusing to overwrite changed symlink placeholder: {path}")
    path.unlink()
    path.symlink_to(target, target_is_directory=(path.parent / target).is_dir())
    repaired += 1
git("config", "core.symlinks", "true")

# docify_macros 0.2.9 locates exported examples using byte offsets, but counts
# each newline as one byte after str::lines() strips CRLF. On Windows checkouts
# this produces incorrect snippets or panics for examples near the end of a file.
# Normalize only tracked Rust files participating in docify to the repository's
# LF form. Preserve all other bytes, including local source edits.
normalized = 0
for relative in git("grep", "-l", "-z", "-F", "docify::", "--", "*.rs").split(b"\0"):
    if not relative:
        continue
    path = root / os.fsdecode(relative)
    if path.is_symlink() or not path.is_file():
        continue
    if not path.resolve().is_relative_to(root):
        raise RuntimeError(f"Rust source path escapes checkout: {path}")
    content = path.read_bytes()
    if b"docify::" in content and b"\r\n" in content:
        path.write_bytes(content.replace(b"\r\n", b"\n"))
        normalized += 1

print(f"WSL checkout ready; restored {repaired} tracked symlinks, normalized {normalized} docify Rust files")
