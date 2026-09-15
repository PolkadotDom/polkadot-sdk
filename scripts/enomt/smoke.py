"""Exercise real Aura/GRANDPA nodes, signed transfers and restart recovery.

Run under WSL: python3 scripts/enomt/smoke.py. Creates a new run directory;
never deletes existing chain data. All RPC and P2P listeners use loopback.
"""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import time
import urllib.request

ALICE = "5GrwvaEF5zXb26Fz9rcQpDWS57CtERHpNehXCPcNoHGKutQY"


def rpc(port, method, params=None):
    data = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or []}).encode()
    request = urllib.request.Request(f"http://127.0.0.1:{port}", data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=8) as response:
        result = json.load(response)
    if "error" in result:
        raise RuntimeError(result["error"])
    return result["result"]


def wait_for(label, predicate, timeout=180):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            result = predicate()
            if result:
                print(f"PASS {label}", flush=True)
                return result
        except (OSError, RuntimeError, ValueError) as error:
            last = str(error)
        time.sleep(1)
    raise AssertionError(f"Timeout: {label}; last error: {last}")


def height(port, finalized=False):
    params = [rpc(port, "chain_getFinalizedHead")] if finalized else []
    return int(rpc(port, "chain_getHeader", params)["number"], 16)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", default=os.environ.get("CARGO_TARGET_DIR") or str(Path.home() / ".cache/enomt-sdk/target"))
    parser.add_argument("--out", default=str(Path.home() / ".cache/enomt-solo/runs" / time.strftime("%Y%m%d-%H%M%S")))
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=False)
    binary = str(Path(args.target) / "debug/solochain-template-node")
    signer = str(Path(args.target) / "debug/enomt-solo-tx")
    verifier = str(Path(args.target) / "debug/enomt-solo-proof")
    block_encoder = str(Path(args.target) / "debug/enomt-solo-block")
    processes = {}
    node_logs = {}
    streams = []
    evidence = {"run": str(out), "checks": [], "passed": False}

    def start(name, port, p2p, bootnode=None):
        log = open(out / f"{name}-{time.time_ns()}.log", "w")
        streams.append(log)
        node_logs[name] = Path(log.name)
        command = [binary, "--chain", "local", f"--{name}", "--database", "nomt",
                   # Public, deterministic P2P identities for this loopback-only test.
                   "--node-key", ("11" if name == "alice" else "22") * 32,
                   "--sync", "full", "--state-pruning", "8", "--blocks-pruning", "archive",
                   "--base-path", str(out / name), "--rpc-port", str(port),
                   "--listen-addr", f"/ip4/127.0.0.1/tcp/{p2p}",
                   "--no-telemetry", "--no-mdns", "--no-prometheus", "--rpc-methods", "unsafe"]
        if bootnode:
            command += ["--bootnodes", bootnode]
        processes[name] = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
        def ready():
            code = processes[name].poll()
            if code is not None:
                tail = Path(log.name).read_text(errors="replace")[-6000:]
                raise AssertionError(f"{name} exited with {code}:\n{tail}")
            return rpc(port, "system_health")
        wait_for(f"{name} RPC starts", ready, 120)

    def stop(name, hard=False):
        process = processes.pop(name)
        process.send_signal(signal.SIGKILL if hard else signal.SIGINT)
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def check(label, value=True):
        assert value, label
        evidence["checks"].append(label)
        print(f"PASS {label}", flush=True)

    try:
        for label, database, sync, state, blocks, expected in [
            ("alternate state backend rejected", "paritydb", "full", "8", "archive", "requires --database nomt"),
            ("warp sync rejected", "nomt", "warp", "8", "archive", "requires --sync full"),
            ("archival state rejected", "nomt", "full", "archive", "archive", "does not support archive state"),
            ("block-body pruning rejected", "nomt", "full", "8", "256", "requires --blocks-pruning archive"),
        ]:
            rejected = subprocess.run(
                [binary, "--chain", "local", "--database", database, "--sync", sync,
                 "--state-pruning", state, "--blocks-pruning", blocks,
                 "--base-path", str(out / "rejected-config"), "--no-telemetry", "--no-prometheus"],
                capture_output=True, text=True, timeout=30,
            )
            check(label, rejected.returncode == 1 and expected in rejected.stderr)
        start("alice", 9957, 30337)
        peer = rpc(9957, "system_localPeerId")
        boot = f"/ip4/127.0.0.1/tcp/30337/p2p/{peer}"
        start("bob", 9958, 30338, boot)
        wait_for("two validators finalize", lambda: min(height(9957, True), height(9958, True)) >= 4)
        genesis = rpc(9957, "chain_getBlockHash", [0])
        check("both nodes use identical genesis", genesis == rpc(9958, "chain_getBlockHash", [0]))
        nonce = rpc(9957, "system_accountNextIndex", [ALICE])
        bob_key = subprocess.check_output([signer, "account-key", "bob"], text=True).strip()
        baseline = rpc(9957, "chain_getFinalizedHead")
        bob_before = bytes.fromhex(rpc(9957, "state_getStorage", [bob_key, baseline])[2:])
        bob_free_before = int.from_bytes(bob_before[16:32], "little")
        tx = subprocess.check_output([signer, genesis, str(nonce)], text=True).strip()
        tx_hash = rpc(9957, "author_submitExtrinsic", [tx])
        evidence["transfer_hash"] = tx_hash
        wait_for("signed transfer enters pool or chain", lambda: rpc(9957, "system_accountNextIndex", [ALICE]) > nonce)
        # Pool nonce alone is not inclusion: require the exact extrinsic in a finalized block.
        def finalized_tx():
            top = height(9957, True)
            for number in range(max(1, top - 15), top + 1):
                block_hash = rpc(9957, "chain_getBlockHash", [number])
                if tx in rpc(9957, "chain_getBlock", [block_hash])["block"]["extrinsics"]:
                    return block_hash
            return None
        transfer_block = wait_for("transfer finalized", finalized_tx)
        evidence["transfer_block"] = transfer_block
        wait_for("follower agrees on transfer block", lambda: rpc(9958, "chain_getBlock", [transfer_block]))
        bob_after = bytes.fromhex(rpc(9957, "state_getStorage", [bob_key, transfer_block])[2:])
        check("recipient balance increased by exact transfer", int.from_bytes(bob_after[16:32], "little") == bob_free_before + 1_000_000_000_000)
        check("follower agrees on resulting account state", rpc(9958, "state_getStorage", [bob_key, transfer_block]) == "0x" + bob_after.hex())
        block = rpc(9957, "chain_getBlock", [transfer_block])
        block_file = out / "transfer-block.json"
        block_file.write_text(json.dumps(block))
        parent = block["block"]["header"]["parentHash"]
        encoded = subprocess.check_output([block_encoder, "encode", str(block_file)], text=True).strip()
        check("valid block reexecutes against parent state", rpc(9957, "state_call", ["Core_execute_block", encoded, parent]) == "0x")
        bad_root = subprocess.check_output([block_encoder, "encode-bad-root", str(block_file)], text=True).strip()
        log_offset = node_logs["alice"].stat().st_size
        try:
            rpc(9957, "state_call", ["Core_execute_block", bad_root, parent])
        except RuntimeError as error:
            # Wasm exposes a trap over RPC; the precise assertion is emitted to the node log.
            diagnostic = node_logs["alice"].read_bytes()[log_offset:].decode(errors="replace")
            check("runtime rejects forged block state root",
                  "Execution failed" in str(error) and "Storage root must match that calculated" in diagnostic)
        else:
            raise AssertionError("runtime accepted forged block state root")
        check("node remains healthy after rejected block execution", bool(rpc(9957, "system_health")))
        absent_key = "0x656e6f6d743a6d697373696e67"
        proof = rpc(9957, "state_getReadProof", [[bob_key, absent_key], transfer_block])
        check("read proof RPC supplies NOMT witness", "Nomt" in proof["proof"])
        for label, keys in [
            ("read proof rejects empty storage key", ["0x"]),
            ("read proof rejects oversized key", ["0x" + "ab" * 1025]),
            ("read proof rejects oversized key batch", ["0x01"] * 1001),
        ]:
            try:
                rpc(9957, "state_getReadProof", [keys, transfer_block])
            except RuntimeError as error:
                check(label, "limit" in str(error).lower() or "1024" in str(error) or "1000" in str(error))
            else:
                raise AssertionError(label + ": request unexpectedly accepted")
        check("node remains healthy after rejected proof requests", bool(rpc(9957, "system_health")))
        witness_file = out / "read-proof.json"
        witness_file.write_text(json.dumps(proof["proof"]["Nomt"]))
        state_root = rpc(9957, "chain_getHeader", [transfer_block])["stateRoot"]
        subprocess.run([verifier, state_root, bob_key, "0x" + bob_after.hex(), str(witness_file)], check=True)
        check("offline proof authenticates account against header root")
        subprocess.run([verifier, state_root, absent_key, "absent", str(witness_file)], check=True)
        check("offline proof authenticates missing key")
        wrong = subprocess.run([verifier, state_root, bob_key, "0x00", str(witness_file)], capture_output=True)
        check("offline verifier rejects forged account value", wrong.returncode == 1)
        missing = subprocess.run([verifier, state_root, "0x1234", "absent", str(witness_file)], capture_output=True)
        check("offline verifier rejects unwitnessed absence", missing.returncode == 1)
        wrong_root = bytearray.fromhex(state_root[2:])
        wrong_root[0] ^= 1
        root_rejection = subprocess.run(
            [verifier, "0x" + wrong_root.hex(), bob_key, "0x" + bob_after.hex(), str(witness_file)],
            capture_output=True,
        )
        check("offline verifier rejects wrong trusted root", root_rejection.returncode == 1)
        # Keep the expected read hash intact and corrupt the authenticated terminal,
        # ensuring this negative test reaches Merkle verification rather than metadata checks.
        corrupt_witness = json.loads(witness_file.read_text())
        account_read = next(read for read in corrupt_witness["operations"]["reads"]
                            if read["key"] == list(bytes.fromhex(bob_key[2:])))
        terminal = corrupt_witness["path_proofs"][account_read["path_index"]]["inner"]["terminal"]
        if "Leaf" in terminal:
            leaf = terminal["Leaf"]
        elif "CollisionLeaf" in terminal:
            leaf = terminal["CollisionLeaf"][0]
        else:
            raise AssertionError("membership witness must contain a leaf terminal")
        leaf["value_hash"][0] ^= 1
        corrupt_file = out / "corrupt-read-proof.json"
        corrupt_file.write_text(json.dumps(corrupt_witness))
        corruption = subprocess.run(
            [verifier, state_root, bob_key, "0x" + bob_after.hex(), str(corrupt_file)],
            capture_output=True,
        )
        check("offline verifier rejects corrupted Merkle terminal", corruption.returncode == 1)
        bad = subprocess.check_output([signer, genesis, str(nonce + 1), "1000000000000", "invalid-signature"], text=True).strip()
        try:
            rpc(9957, "author_submitExtrinsic", [bad])
        except RuntimeError as error:
            check("invalid signature rejected", "bad signature" in str(error))
        else:
            raise AssertionError("invalid signature accepted")
        try:
            rpc(9957, "author_submitExtrinsic", [tx])
        except RuntimeError as error:
            check("finalized transaction replay rejected", any(message in str(error).lower()
                  for message in ("outdated", "already imported", "temporarily banned")))
        else:
            raise AssertionError("finalized transaction replay accepted")
        # A different payload bypasses the pool's exact-hash ban and proves the
        # runtime rejects reuse of the spent nonce itself.
        spent_nonce = subprocess.check_output(
            [signer, genesis, str(nonce), "1000000000001"], text=True).strip()
        try:
            rpc(9957, "author_submitExtrinsic", [spent_nonce])
        except RuntimeError as error:
            check("different transaction with spent nonce rejected", "outdated" in str(error).lower())
        else:
            raise AssertionError("spent nonce accepted with a new transaction hash")
        wait_for("past state canonicalization window", lambda: min(height(9957, True), height(9958, True)) >= 15)
        old_block = rpc(9957, "chain_getBlockHash", [1])
        def old_state_pruned():
            try:
                rpc(9957, "state_getStorage", [bob_key, old_block])
            except RuntimeError as error:
                evidence["pruned_state_error"] = str(error)
                return True
            return False
        wait_for("old state pruned after finalized canonicalization", old_state_pruned)
        check("block body retained after state pruning", bool(rpc(9957, "chain_getBlock", [old_block])))
        check("current state remains readable after pruning", bool(rpc(9957, "state_getStorage", [bob_key])))
        before = min(height(9957, True), height(9958, True))
        common = rpc(9957, "chain_getBlockHash", [before])
        check("finalized block/root agreement", common == rpc(9958, "chain_getBlockHash", [before]))
        killed_restart_best = max(height(9957), height(9958))
        evidence["killed_restart_best_before"] = killed_restart_best
        stop("bob", hard=True)
        start("bob", 9958, 30338, boot)
        wait_for("killed follower restarts and finalizes", lambda: min(height(9957, True), height(9958, True)) > killed_restart_best)
        check("restart preserves finalized history", common == rpc(9958, "chain_getBlockHash", [before]))
        clean_restart_best = max(height(9957), height(9958))
        evidence["clean_restart_best_before"] = clean_restart_best
        stop("bob")
        stop("alice")
        start("alice", 9957, 30337)
        peer = rpc(9957, "system_localPeerId")
        start("bob", 9958, 30338, f"/ip4/127.0.0.1/tcp/30337/p2p/{peer}")
        wait_for("both nodes resume after clean restart", lambda: min(height(9957, True), height(9958, True)) > clean_restart_best)
        check("clean restart preserves genesis", rpc(9957, "chain_getBlockHash", [0]) == genesis)
        evidence["finalized_height"] = min(height(9957, True), height(9958, True))
        with open(out / "blocks.jsonl", "w") as export:
            for number in range(1, evidence["finalized_height"] + 1):
                block_hash = rpc(9957, "chain_getBlockHash", [number])
                export.write(json.dumps(rpc(9957, "chain_getBlock", [block_hash])) + "\n")
        check("exported finalized blocks for independent replay test")
        evidence["passed"] = True
    finally:
        for name in list(processes):
            stop(name)
        for stream in streams:
            stream.close()
        (out / "result.json").write_text(json.dumps(evidence, indent=2) + "\n")
        print(f"Evidence: {out / 'result.json'}", flush=True)


if __name__ == "__main__":
    main()
