"""Try a fixed 0.1 UNIT transfer with two disposable e-NOMT demo accounts."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request

import faucet

spec = importlib.util.spec_from_file_location("public", faucet.HERE.parent / "verify-public.py")
public = importlib.util.module_from_spec(spec)
spec.loader.exec_module(public)
require = public.require
AMOUNT = faucet.UNIT // 10
DEPOSIT = faucet.UNIT // 1000


def sign(signer, path, *args):
    with faucet.open_seed(path) as seed:
        result = subprocess.run([signer, *map(str, args)], stdin=seed, capture_output=True,
                                check=True, timeout=15)
    return result.stdout.decode("ascii").strip()


def new(wallet, signer, genesis):
    require(public.is_hash(genesis), "Use the published parachain genesis hash")
    require(hasattr(os, "O_NOFOLLOW") and not wallet.resolve().is_relative_to(faucet.HERE),
            "Choose a private Linux directory outside the faucet tree")
    wallet.mkdir(mode=0o700)
    data = {"genesis": genesis}
    for name in ("account", "recipient"):
        path = wallet / (name + ".seed")
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as seed:
            seed.write(b"0x" + os.urandom(32).hex().encode("ascii"))
        data[name] = sign(signer, path, "faucet-account")
        require(faucet.ADDRESS.fullmatch(data[name]), "Failed to derive a demo address")
    require(data["account"] != data["recipient"], "Duplicate demo accounts")
    (wallet / "accounts.json").write_text(json.dumps(data, indent=2))
    return data


def load_wallet(wallet, signer):
    info = wallet.lstat()
    require(not wallet.is_symlink() and wallet.is_dir() and not info.st_mode & 0o077
            and info.st_uid == os.geteuid(), "Expected the private directory created by new")
    data = json.loads((wallet / "accounts.json").read_text())
    require(public.is_hash(data["genesis"]), "Invalid parachain genesis")
    for name in ("account", "recipient"):
        actual = sign(signer, wallet / (name + ".seed"), "faucet-account")
        require(actual == data[name] and faucet.ADDRESS.fullmatch(actual),
                "Disposable account does not match its saved address")
    require(data["account"] != data["recipient"], "Duplicate demo accounts")
    return data


def claim(origin, data):
    public.endpoint(origin)
    require(urllib.parse.urlsplit(origin).path in ("", "/"), "Use the faucet origin without a path")
    origin = origin.rstrip("/")
    client = urllib.request.build_opener(public.NoRedirect)
    with client.open(origin + "/config", timeout=20) as response:
        config = json.loads(response.read(4096))
    require(config["genesis"] == data["genesis"], "Wrong faucet genesis")
    request = urllib.request.Request(
        origin + "/claim", json.dumps({"address": data["account"]}).encode(),
        {"Origin": origin, "Content-Type": "application/json"},
    )
    with client.open(request, timeout=60) as response:
        result = json.loads(response.read(4096))
        require(response.status == 202 and result["status"] == "submitted"
                and public.is_hash(result["hash"]), "Faucet submission unconfirmed")
    return {"account": data["account"], "status": "submitted", "hash": result["hash"]}


def read_accounts(url, verifier, keys, block, header):
    """Verify both account values or absences against the same header."""
    proof = public.rpc(url, "state_getReadProof", keys, block)
    require(proof["at"] == block and set(proof["proof"]) == {"Nomt"},
            "Missing e-NOMT account proof")
    accounts = []
    with tempfile.TemporaryDirectory() as tmp:
        witness = Path(tmp) / "witness.json"
        witness.write_text(json.dumps(proof["proof"]["Nomt"]))
        for key in keys:
            value = public.rpc(url, "state_getStorage", key, block)
            require(value is None or re.fullmatch(r"0x(?:[0-9a-f]{2}){32,256}", value),
                    "Invalid account data")
            confirmed = public.helper(verifier, header["stateRoot"], key, value or "absent",
                                      str(witness))
            require(confirmed == "verified", "Account proof did not verify")
            raw = bytes.fromhex(value[2:]) if value else b""
            accounts.append((int.from_bytes(raw[:4], "little"),
                             int.from_bytes(raw[16:32], "little")))
    return accounts


def transfer(wallet, signer, data, url, timeout):
    public.endpoint(url)
    genesis, sender, dest = data["genesis"], data["account"], data["recipient"]
    require(public.rpc(url, "chain_getBlockHash", 0) == genesis, "Wrong parachain genesis")
    version = public.rpc(url, "state_getRuntimeVersion")
    expected = f"{version['specName']} {version['specVersion']} {version['transactionVersion']}"
    require(public.helper(signer, "faucet-version") == expected, "Signer and runtime differ")
    require(not public.rpc(url, "system_health")["isSyncing"], "Follower still syncing")
    keys = [public.helper(signer, "account-key", address) for address in (sender, dest)]
    verifier = signer.with_name("enomt-para-proof")
    deadline = time.monotonic() + timeout
    while True:
        checkpoint = public.rpc(url, "chain_getFinalizedHead")
        header = public.header(url, checkpoint)
        height = int(header["number"], 16)
        if height and public.rpc(url, "state_getStorage", keys[0], checkpoint):
            break
        require(time.monotonic() < deadline, "Waiting for faucet funds timed out")
        time.sleep(3)
    before = read_accounts(url, verifier, keys, checkpoint, header)
    require(before == [(0, faucet.UNIT), (0, 0)], "Expected two fresh accounts and exactly 1 UNIT")
    require(public.rpc(url, "system_accountNextIndex", sender) == 0, "Pending demo transfer")
    best = int(public.rpc(url, "chain_getHeader")["number"], 16)
    require(height <= best < height + 32, "Waiting for a recent finalized block")
    tx = sign(signer, wallet / "account.seed", "demo-sign", genesis, 0, height, checkpoint,
              dest, sender)
    require(re.fullmatch("0x(?:[0-9a-f]{2}){100,512}", tx), "Invalid signed transfer")
    fee = int(public.rpc(url, "payment_queryInfo", tx, checkpoint)["partialFee"])
    require(0 < fee <= faucet.UNIT - AMOUNT - DEPOSIT, "Unexpected fee estimate")
    digest = "0x" + hashlib.blake2b(bytes.fromhex(tx[2:]), digest_size=32).hexdigest()
    require(public.rpc(url, "author_submitExtrinsic", tx) == digest, "Submission hash mismatch")
    first = height + 1
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and first < height + 64:
        head = public.rpc(url, "chain_getFinalizedHead")
        latest = int(public.header(url, head)["number"], 16)
        for number in range(first, min(latest + 1, height + 64)):
            block = public.rpc(url, "chain_getBlockHash", number)
            require(public.is_hash(block), "Invalid finalized block hash")
            body = public.rpc(url, "chain_getBlock", block)["block"]
            if tx not in body["extrinsics"]:
                continue
            header = public.header(url, block)
            require(int(header["number"], 16) == number and header == body["header"],
                    "Inconsistent transaction block header")
            after = read_accounts(url, verifier, keys, block, header)
            (nonce, remaining), recipient = after
            require(nonce == 1 and recipient == (0, AMOUNT), "Unexpected transfer result")
            paid = faucet.UNIT - AMOUNT - remaining
            require(remaining >= DEPOSIT and paid > 0, "Unexpected fee or sender balance")
            return {"genesis": genesis, "hash": digest, "account": dest, "height": number,
                    "block": block, "stateRoot": header["stateRoot"], "proofVerified": True,
                    "sender": sender, "senderFreeBaseUnits": str(remaining),
                    "freeBaseUnits": str(AMOUNT), "estimatedFeeBaseUnits": str(fee),
                    "feeBaseUnits": str(paid)}
        first = latest + 1
        time.sleep(3)
    raise TimeoutError(f"Finalized transfer not yet confirmed. Check transaction {digest}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["new", "claim", "transfer"])
    parser.add_argument("--wallet", required=True, type=Path, help="disposable demo directory")
    parser.add_argument("--bin-dir", type=Path, default=Path.home() / ".cache/enomt-parachain/bin")
    parser.add_argument("--genesis", help="new requires the pinned parachain genesis hash")
    parser.add_argument("--faucet", help="claim requires the HTTPS faucet origin")
    parser.add_argument("--rpc", help="transfer requires the HTTPS parachain RPC endpoint")
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args()
    if not {"new": args.genesis, "claim": args.faucet, "transfer": args.rpc}[args.action]:
        parser.error("supply --genesis to new, --faucet to claim or --rpc to transfer")
    signer = args.bin_dir / "enomt-para-tx"
    if not signer.is_file():
        parser.error("build enomt-para-tx or set --bin-dir to the matching tools directory")
    try:
        if args.action == "new":
            result = new(args.wallet, signer, args.genesis)
        else:
            data = load_wallet(args.wallet, signer)
            if args.action == "claim":
                result = claim(args.faucet, data)
            else:
                result = transfer(args.wallet, signer, data, args.rpc, args.timeout)
        print(json.dumps(result, indent=2))
    except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Demo {args.action} failed: {error}\n")


if __name__ == "__main__":
    main()
