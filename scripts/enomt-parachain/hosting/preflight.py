"""Check the local Polkadot relay and a trusted e-NOMT registration bundle before startup."""
import argparse
from contextlib import closing
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import stat
import subprocess


POLKADOT = "0x91b171bb158e2d3848fa23a9f1c25182fb8e20313b2c1eb49219da7a70ce90c3"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def relay(method, *params):
    payload = json.dumps(dict(jsonrpc="2.0", id=1, method=method, params=params))
    with closing(http.client.HTTPConnection("127.0.0.1", 9945, timeout=5)) as conn:
        conn.request("POST", "/", payload, {"Content-Type": "application/json"})
        response = conn.getresponse()
        reply = json.loads(response.read(131072))
        require(response.status == 200 and reply.get("id") == 1 and "error" not in reply,
                "relay query failed")
        return reply["result"]


def check_relay():
    require(relay("chain_getBlockHash", 0) == POLKADOT, "wrong relay genesis")
    health = relay("system_health")
    require(health["isSyncing"] is False and health["peers"] > 0, "relay not ready")
    methods = set(relay("rpc_methods")["methods"])
    require({"state_getReadProof", "state_call", "chain_subscribeFinalizedHeads",
             "chain_subscribeNewHeads"} <= methods, "relay RPC methods missing")
    head = relay("chain_getFinalizedHead")
    require(int(relay("chain_getHeader", head)["number"], 16) > 0, "no relay finality")


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for data in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(data)
    return digest.hexdigest()


def private(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and
            not info.st_mode & 0o077, "expected an owner-only regular key file")


def check_bundle(role, config=Path("/etc/enomt"), base=Path("/var/lib/enomt"),
                 node=Path("/usr/local/bin/parachain-template-node")):
    manifest = json.loads((config / "manifest.json").read_bytes())
    raw = config / "raw.json"
    require(sha256(raw) == manifest["sha256"]["raw.json"], "raw spec hash mismatch")
    require(sha256(node) == manifest["nodeSha256"], "node binary hash mismatch")
    spec = json.loads(raw.read_bytes())
    chain = spec["id"]
    require(spec["chainType"] == "Live" and spec["relay_chain"] == "polkadot"
            and manifest["relayChain"] == "polkadot"
            and chain == manifest["chainId"] == f'enomt-polkadot-{manifest["paraId"]}'
            and re.fullmatch(r"enomt-polkadot-[1-9][0-9]{0,9}", chain),
            "wrong chain or para ID")
    peer = base / "peer"
    private(peer)
    public_id = subprocess.check_output([node, "key", "inspect-node-key", "--file", peer],
                                        text=True, timeout=10).strip()
    is_bootnode = any(addr.endswith(f"/tcp/30333/p2p/{public_id}") for addr in spec["bootNodes"])
    require(is_bootnode == (role == "follower"), "wrong bootstrap identity")
    keystore = base / "chains" / chain / "keystore"
    aura = list(keystore.glob("61757261*"))
    if role == "collator":
        require(len(aura) == 1 and "0x" + aura[0].name[8:] in manifest["auraPublicKeys"],
                "expected exactly one authorized Aura key")
        private(aura[0])
    else:
        require(not aura, "follower must not have Aura keys")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=["relay", "collator", "follower"])
    args = parser.parse_args()
    try:
        check_relay()
        if args.role != "relay":
            check_bundle(args.role)
        print(f"Ready for {args.role}")
    except (OSError, KeyError, ValueError, TypeError, http.client.HTTPException,
            subprocess.SubprocessError) as error:
        parser.exit(1, f"Preflight failed: {error}\n")
