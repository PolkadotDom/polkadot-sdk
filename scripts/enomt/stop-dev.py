"""Stop this workspace's managed dev node, checking process identity before signaling."""
import json
import os
from pathlib import Path
import signal
import time

base = Path(os.environ.get("ENOMT_DATA_DIR", str(Path.home() / ".cache/enomt-solo/dev-chain")))
record = json.loads((base / "managed-process.json").read_text())
proc = Path(f"/proc/{int(record['pid'])}")
if not proc.exists():
    raise SystemExit("Managed node is already stopped.")
started = (proc / "stat").read_text().split(") ", 1)[1].split()[19]
args = (proc / "cmdline").read_bytes().rstrip(b"\0").decode().split("\0")
if started != record["process_start_ticks"] or args[0] != record["binary"]:
    raise SystemExit("Process identity changed; no signal sent.")
if "--base-path" not in args or args[args.index("--base-path") + 1] != str(base):
    raise SystemExit("Process data directory differs; no signal sent.")
os.kill(record["pid"], signal.SIGINT)
for _ in range(300):
    try:
        state = (proc / "stat").read_text().split(") ", 1)[1].split()[0]
    except FileNotFoundError:
        state = None
    if state in (None, "Z"):
        print("Managed dev node stopped; chain data retained.")
        break
    time.sleep(0.1)
else:
    raise SystemExit("Shutdown requested but not completed within 30 seconds; inspect node.log.")
