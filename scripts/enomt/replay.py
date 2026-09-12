"""Verify full block replay and rejection of a validly sealed, incorrect state root.

Run under WSL after smoke.py has exported finalized blocks 1..N. Creates a new
directory and database, keeps all logs, and never deletes existing chain data.
"""
import argparse
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import time
import urllib.request


def read_blocks(path):
    # Accept both JSONL and the CLI's concatenated SignedBlock JSON stream.
    text = path.read_text()
    decoder = json.JSONDecoder()
    blocks = []
    offset = 0
    while offset < len(text):
        if text[offset].isspace():
            offset += 1
            continue
        block, offset = decoder.raw_decode(text, offset)
        blocks.append(block)
    if len(blocks) < 2:
        raise ValueError("source must contain at least blocks 1 and 2")
    for number, signed in enumerate(blocks, 1):
        if int(signed["block"]["header"]["number"], 16) != number:
            raise ValueError("source must contain contiguous blocks starting at 1")
    return blocks


def rpc(port, method, params=None):
    data = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                       "params": params or []}).encode()
    request = urllib.request.Request(f"http://127.0.0.1:{port}", data,
                                     {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=15) as response:
        result = json.load(response)
    if "error" in result:
        raise RuntimeError(result["error"])
    return result["result"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--target", default=os.environ.get(
        "CARGO_TARGET_DIR") or str(Path.home() / ".cache/enomt-sdk/target"), type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    blocks = read_blocks(args.source)
    args.out.mkdir(parents=True, exist_ok=False)
    node = str(args.target / "debug/solochain-template-node")
    helper = str(args.target / "debug/enomt-solo-block")
    signer = str(args.target / "debug/enomt-solo-tx")
    verifier = str(args.target / "debug/enomt-solo-proof")
    evidence = {"source": str(args.source.resolve()), "blocks": len(blocks),
                "checks": [], "passed": False}
    process = None
    node_log = None

    def check(label, value):
        if not value:
            raise AssertionError(label)
        evidence["checks"].append(label)
        print(f"PASS {label}", flush=True)

    def run_logged(label, command, timeout=300):
        log_path = args.out / f"{label}.log"
        with log_path.open("w") as log:
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT,
                                    timeout=timeout)
        return result.returncode, log_path.read_text(errors="replace")

    common = ["--chain", "local", "--base-path", str(args.out / "chain"),
              "--database", "nomt", "--state-pruning", "8", "--blocks-pruning", "archive"]
    try:
        prefix = args.out / "valid-prefix.jsonl"
        prefix.write_text("\n".join(json.dumps(block) for block in blocks[:-1]) + "\n")
        final_file = args.out / "valid-final.json"
        final_file.write_text(json.dumps(blocks[-1]) + "\n")
        final_hash = subprocess.check_output([helper, "hash", str(final_file)], text=True).strip()
        bad_file = args.out / "invalid-final.json"
        bad_json = subprocess.check_output([helper, "resign-bad-root", str(final_file)], text=True)
        bad_file.write_text(bad_json)
        bad_block = json.loads(bad_json)
        expected_bad = json.loads(json.dumps(blocks[-1]))
        expected_bad["block"]["header"]["stateRoot"] = bad_block["block"]["header"]["stateRoot"]
        expected_bad["block"]["header"]["digest"]["logs"][-1] = bad_block["block"]["header"]["digest"]["logs"][-1]
        expected_bad["justifications"] = None
        check("fixture changes only state root and Aura seal",
              bad_block == expected_bad and
              bad_block["block"]["header"]["stateRoot"] != blocks[-1]["block"]["header"]["stateRoot"])
        code, output = run_logged("import-prefix", [node, "import-blocks", str(prefix), *common])
        check("valid prefix imports through full execution", code == 0)
        code, output = run_logged("reject-invalid-root", [node, "import-blocks", str(bad_file), *common])
        check("invalid state-root import exits normally with failure", code == 1)
        check("failure specifically identifies computed state-root mismatch",
              "Storage root must match that calculated" in output)
        code, output = run_logged("import-valid-final", [node, "import-blocks", str(final_file), *common])
        check("original final block imports after rejection", code == 0)

        # Inspect the persisted replay database using a non-authoring local node.
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        node_log = (args.out / "inspect-node.log").open("w")
        process = subprocess.Popen(
            [node, *common, "--sync", "full", "--rpc-port", str(port),
             "--node-key", "33" * 32,
             "--listen-addr", "/ip4/127.0.0.1/tcp/0", "--in-peers", "0", "--out-peers", "0",
             "--no-mdns", "--no-telemetry", "--no-prometheus", "--rpc-methods", "unsafe"],
            stdout=node_log, stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 120
        while True:
            if process.poll() is not None:
                raise AssertionError("inspection node exited; see inspect-node.log")
            try:
                rpc(port, "system_health")
                break
            except (OSError, RuntimeError, ValueError):
                if time.monotonic() >= deadline:
                    raise AssertionError("inspection RPC did not start")
                time.sleep(1)
        check("replayed best hash equals exported final block", rpc(port, "chain_getBlockHash") == final_hash)
        check("persisted final header equals source",
              rpc(port, "chain_getHeader", [final_hash]) == blocks[-1]["block"]["header"])
        bad_hash = subprocess.check_output([helper, "hash", str(bad_file)], text=True).strip()
        check("rejected header is absent from persisted chain", rpc(port, "chain_getHeader", [bad_hash]) is None)

        key = subprocess.check_output([signer, "account-key", "bob"], text=True).strip()
        value = rpc(port, "state_getStorage", [key, final_hash])
        check("replayed account state is readable", isinstance(value, str) and value.startswith("0x"))
        proof = rpc(port, "state_getReadProof", [[key], final_hash])
        witness_file = args.out / "replayed-account-proof.json"
        witness_file.write_text(json.dumps(proof["proof"]["Nomt"]))
        expected_root = blocks[-1]["block"]["header"]["stateRoot"]
        code, _ = run_logged("verify-replayed-state", [verifier, expected_root, key, value, str(witness_file)])
        check("replayed state authenticates against original header root", code == 0)
        evidence.update({"passed": True, "final_hash": final_hash, "state_root": expected_root})
    finally:
        if process is not None and process.poll() is None:
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if node_log is not None:
            node_log.close()
        (args.out / "result.json").write_text(json.dumps(evidence, indent=2) + "\n")
        print(f"Evidence: {args.out / 'result.json'}", flush=True)


if __name__ == "__main__":
    main()
