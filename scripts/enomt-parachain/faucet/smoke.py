"""Send one local Alice transfer through the HTTP faucet and verify finalized state."""
import argparse
from contextlib import closing, redirect_stderr
import hashlib
import http.client
import io
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import time

import community
import faucet


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def post(port, address):
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=60)) as conn:
        conn.request("POST", "/claim", json.dumps({"address": address}), {
            "Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}",
        })
        response = conn.getresponse()
        return response.status, json.load(response)


def wait_for_transfer(app, peer, receipt, first, timeout):
    deadline = time.monotonic() + timeout
    key = receipt["accountKey"]
    while time.monotonic() < deadline:
        head = app.rpc("chain_getFinalizedHead")
        final_height = int(app.rpc("chain_getHeader", head)["number"], 16)
        for height in range(first, final_height + 1):
            block = app.rpc("chain_getBlockHash", height)
            body = app.rpc("chain_getBlock", block)["block"]
            for xt in body["extrinsics"]:
                digest = hashlib.blake2b(bytes.fromhex(xt[2:]), digest_size=32).hexdigest()
                if "0x" + digest != receipt["hash"]:
                    continue
                state = app.rpc("state_getStorage", key, block)
                require(state and state == faucet.rpc(peer, "state_getStorage", key, block),
                        "Missing or inconsistent recipient state")
                balance = int.from_bytes(bytes.fromhex(state[2:])[16:32], "little")
                require(balance == faucet.UNIT, "Expected a fresh balance of exactly 1 UNIT")
                proof = app.rpc("state_getReadProof", [key], block)
                require(proof["at"] == block and set(proof["proof"]) == {"Nomt"},
                        "Missing e-NOMT witness for the recipient")
                verifier = app.args.signer.with_name("enomt-para-proof")
                witness = app.args.db.with_name("witness.json")
                witness.write_text(json.dumps(proof["proof"]["Nomt"]))
                root = body["header"]["stateRoot"]
                result = subprocess.check_output([verifier, root, key, state, witness],
                                                 text=True, stderr=subprocess.PIPE)
                require(result.strip() == "verified", "Recipient proof failed")
                return {"finalizedHeight": final_height, "block": block, "height": height,
                        "stateRoot": root, "freeBaseUnits": str(balance), "proofVerified": True}
        first = final_height + 1
        time.sleep(2)
    raise TimeoutError("The transfer was not found in a finalized block")


def run(args, folder):
    genesis = faucet.rpc(args.rpc_port, "chain_getBlockHash", 0)
    require(genesis == faucet.rpc(args.peer_port, "chain_getBlockHash", 0),
            "The local parachain nodes must agree on genesis")
    with faucet.ThreadingHTTPServer(("127.0.0.1", 0), faucet.Handler) as server:
        port = server.server_port
        options = faucet.parse_args(["--local-alice", "--genesis", genesis,
                                     "--rpc-port", str(args.rpc_port), "--port", str(port),
                                     "--db", str(folder / "claims.sqlite3"),
                                     "--signer", str(args.signer)])
        server.app = app = faucet.Faucet(options, None)
        # The test-only wallet is removed with the temporary directory.
        wallet = folder / "demo"
        data = community.new(wallet, options.signer, genesis)
        address = data["account"]
        key = app.signer("account-key", address)
        initial = app.rpc("chain_getFinalizedHead")
        first = int(app.rpc("chain_getHeader", initial)["number"], 16) + 1
        require(app.rpc("state_getStorage", key, initial) is None, "Recipient already exists")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            receipt = community.claim(app.origin, data)
            receipt["accountKey"] = key
            require(post(port, address)[0] == 429, "Duplicate claim was not refused")
        finally:
            server.shutdown()
            thread.join()
        observed = wait_for_transfer(app, args.peer_port, receipt, first, args.timeout)
        result = {"passed": True, "genesis": genesis, "account": address, "hash": receipt["hash"],
                  "duplicateRejected": True, **observed}
        if args.community:
            saved = community.load_wallet(wallet, options.signer)
            url = f"http://127.0.0.1:{args.rpc_port}/"
            result["transfer"] = community.transfer(
                wallet, options.signer, saved, url, args.timeout)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--signer", type=Path,
                        default=Path.home() / ".cache/enomt-parachain/bin/enomt-para-tx")
    parser.add_argument("--rpc-port", type=int, default=9951)
    parser.add_argument("--peer-port", type=int, default=9950)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--community", action="store_true",
                        help="Also sign, submit and verify a 0.1 UNIT transfer")
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory() as tmp, redirect_stderr(io.StringIO()):
            evidence = run(args, Path(tmp))
    except Exception as error:
        print(json.dumps({"passed": False, "error": f"{type(error).__name__}: {error}"}))
        raise SystemExit(1)
    print(json.dumps(evidence, indent=2))
