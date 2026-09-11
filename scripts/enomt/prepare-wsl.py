"""Prepare a Windows Git checkout for Linux Rust builds without changing source semantics."""
import os
from pathlib import Path
import subprocess

root = Path(__file__).resolve().parents[2]


def git(*args):
    return subprocess.check_output(["git", "-C", str(root), *args])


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
