"""Prepare an offline e-NOMT registration bundle for a demo parachain on Polkadot.

The operator must confirm control of each sr25519 key and check the actual relay's
registration limits. Only pass public SS58 addresses in the parachain's format (42).
Compare the manifest's hex keys with the collator and faucet public keys.
This command does not contact a relay or submit a transaction.
"""
import argparse
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import subprocess
import tempfile


FAUCET_BALANCE = 1_000_000 * 10**12  # UNIT in base units.
PROPERTIES = {"tokenSymbol": "UNIT", "tokenDecimals": 12, "ss58Format": 42}
BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"

# FRAME Twox128(pallet) ++ Twox128(item) prefixes for this runtime.
PARA_ID = "0x0d715f2646c8f85767b5d2764bb2782604a74d81251e398fd8a0a4d55023bb3f"
AURA = "0x57f8dc2f5ab09467896f47300f0424385e0621c4869aa60c02be9adcc98a0d1d"
AURA_EXT = "0x3c311d57d4daf52904616cf69648081e5e0621c4869aa60c02be9adcc98a0d1d"
ACCOUNT = "0x26aa394eea5630e07c48ae0c9558cef7b99d880ec681799c0cf30e8886371da9"
ISSUANCE = "0xc2261276cc9d1f8598ea4b6a74b15c2f57c875e4cff74148e4628f264b974c80"
LAST_UPGRADE = "0x26aa394eea5630e07c48ae0c9558cef7f9cce9c888469bb1a0dceaa129672ef8"
MANAGER_UNLOCK = "0xa985552a32e022b9dbafb46451b405779e3cc77f6bc99e2b03ee70edb039f87d"
UNLOCK_FLAG = "--enable-manager-unlock-accept-privileges-and-0-01-dot-fee"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def account_id(address):
    # SS58 format 42 + AccountId32 + two checksum bytes. Never accept seed-shaped hex.
    require(len(address) == 48 and all(c in BASE58 for c in address),
            "Expected an SS58 format 42 public address")
    number = 0
    for char in address:
        number = number * 58 + BASE58.index(char)
    raw = number.to_bytes(36, "big")
    require(raw[:2] == b"\x00\x2a", "Expected an SS58 format 42 public address")
    checksum = hashlib.blake2b(b"SS58PRE" + raw[1:-2]).digest()[:2]
    require(raw[-2:] == checksum, "Incorrect SS58 checksum")
    return raw[2:-2]


def check_bootnode(address):
    # The SDK parses the complete MultiaddrWithPeerId when it generates the raw spec.
    match = re.fullmatch(r"/(dns[46]?|ip[46])/([^/\s]+)/tcp/(\d{1,5})(?:/wss?)?/p2p/(\w+)",
                         address)
    require(match and 1 <= int(match[3]) <= 65535, "Expected a TCP bootnode with /p2p/peer-id")
    host = match[2].lower().rstrip(".")
    if match[1].startswith("ip"):
        require(ipaddress.ip_address(host).is_global, "Expected a public bootnode IP")
    else:
        require("." in host and not host.endswith((".localhost", ".local")),
                "Expected a public bootnode DNS name")


def make_spec(local, relay, para_id, aura, faucet, bootnodes, manager_unlock=False):
    require(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", relay), "Expected a relay chain ID")
    require(not manager_unlock or relay == "polkadot", "Manager unlock requires Polkadot")
    require(1 <= para_id < 2**32, "Expected a nonzero u32 parachain ID")
    require(1 <= len(aura) <= 16, "Supply 1 to 16 Aura authorities")
    require(bootnodes and len(set(bootnodes)) == len(bootnodes), "Supply distinct bootnodes")
    for address in bootnodes:
        check_bootnode(address)
    require(local["properties"] == PROPERTIES, "Unexpected token or address format")
    genesis = local["genesis"]["runtimeGenesis"]
    preset = genesis["patch"]
    require(set(preset) == {"parachainInfo", "aura", "balances"}, "Unexpected runtime preset")
    excluded = {account_id(key) for key, _ in preset["balances"]["balances"]}
    excluded.update(account_id(key) for key in preset["aura"]["authorities"])
    # Sr25519Keyring::One and ::Two are outside the local preset's well_known() set.
    excluded.update([
        bytes(32),
        bytes.fromhex("ac859f8a216eeb1b320b4c76d118da3d7407fa523484d0a980126d3b4d0d220a"),
        bytes.fromhex("1254f7017f0b8347ce7ab14f96d818802e7e9e0c0d1b7c9acb3c726b080e7a03"),
    ])
    keys = {account_id(key) for key in [*aura, faucet]}
    require(len(keys) == len(aura) + 1, "Aura and faucet keys must all be distinct")
    require(keys.isdisjoint(excluded), "Development and zero keys are forbidden")
    # Replace the complete patch, including all endowments and authorities.
    patch = {
        "aura": {"authorities": aura},
        "balances": {"balances": [[faucet, FAUCET_BALANCE]]},
        "parachainInfo": {"parachainId": para_id},
    }
    if manager_unlock:
        patch["managerUnlock"] = {"enabled": True}
    chain_id = f"enomt-{relay}-{para_id}"
    return {
        "name": f"e-NOMT Testnet ({relay} {para_id})",
        "id": chain_id, "chainType": "Live", "protocolId": chain_id, "relay_chain": relay,
        "bootNodes": bootnodes, "properties": PROPERTIES, "telemetryEndpoints": None,
        "codeSubstitutes": {},
        "genesis": {"runtimeGenesis": {"code": genesis["code"], "patch": patch}},
    }


def unhex(value):
    require(value.startswith("0x"), "Expected a hex export")
    return bytes.fromhex(value[2:])


def check_raw(raw, spec):
    for name, value in spec.items():
        if name != "genesis":
            require(raw[name] == value, f"Raw spec changed {name}")
    storage = raw["genesis"]["raw"]
    require(not storage["childrenDefault"], "Unexpected child storage")
    top = storage["top"]
    genesis = spec["genesis"]["runtimeGenesis"]
    require(top["0x3a636f6465"] == genesis["code"], "Unexpected raw validation code")
    require(unhex(top[LAST_UPGRADE]).endswith(b"\x5cenomt-parachain-runtime"),
            "Unexpected runtime name")
    patch = genesis["patch"]
    if patch.get("managerUnlock", {}).get("enabled"):
        require(top.get(MANAGER_UNLOCK) == "0x01", "Manager unlock not enabled in storage")
    else:
        require(MANAGER_UNLOCK not in top, "Unexpected manager unlock in storage")
    para_id = patch["parachainInfo"]["parachainId"]
    require(unhex(top[PARA_ID]) == para_id.to_bytes(4, "little"), "Wrong parachain ID")
    authorities = patch["aura"]["authorities"]
    # At most 16 authorities, so the SCALE compact count uses a single byte.
    encoded = bytes([len(authorities) << 2]) + b"".join(map(account_id, authorities))
    require(unhex(top[AURA]) == unhex(top[AURA_EXT]) == encoded, "Wrong Aura authorities")
    faucet = account_id(patch["balances"]["balances"][0][0])
    suffix = hashlib.blake2b(faucet, digest_size=16).hexdigest() + faucet.hex()
    accounts = [key for key in top if key.startswith(ACCOUNT)]
    require(accounts == [ACCOUNT + suffix], "Expected only the faucet account in storage")
    # System.Account contains four u32 fields before the free u128 balance.
    free = unhex(top[accounts[0]])[16:32]
    require(free == unhex(top[ISSUANCE]) == FAUCET_BALANCE.to_bytes(16, "little"),
            "Wrong faucet balance or issuance")


def digest(value):
    return "0x" + hashlib.blake2b(value, digest_size=32).hexdigest()


def node_sha256(node):
    sha = hashlib.sha256()
    with node.open("rb") as stream:
        for chunk in iter(lambda: stream.read(2**20), b""):
            sha.update(chunk)
    return sha.hexdigest()


def export(args):
    node = args.node.resolve(strict=True)
    node_stat = node.stat()
    require(not args.out.exists(), "Use a fresh output directory")

    def run(command, chain, *flags):
        return subprocess.check_output([node, command, "--chain", chain, *flags], timeout=300)

    local = json.loads(run("export-chain-spec", "local"))
    spec = make_spec(local, args.relay_chain, args.para_id, args.aura, args.faucet,
                     args.bootnode, args.manager_unlock)
    with tempfile.TemporaryDirectory() as work:
        plain, raw = Path(work) / "spec.json", Path(work) / "raw.json"
        plain.write_text(json.dumps(spec, indent=2) + "\n")
        raw.write_bytes(run("export-chain-spec", plain, "--raw"))
        check_raw(json.loads(raw.read_bytes()), spec)
        head = run("export-genesis-head", raw, "--raw")
        require(len(head) == 98 and head.startswith(bytes(33)) and head[-1] == 0,
                "Unexpected genesis header")
        require(head == run("export-genesis-head", plain, "--raw"),
                "Plain and raw genesis heads differ")
        code = run("export-genesis-wasm", raw, "--raw")
        require(code == unhex(spec["genesis"]["runtimeGenesis"]["code"]),
                "Exported validation code differs from genesis")
        require(9 <= len(code) <= 5 * 1024 * 1024, "Code outside SDK size limits")
        files = {
            plain.name: plain.read_bytes(), raw.name: raw.read_bytes(),
            "genesis-head.hex": ("0x" + head.hex()).encode(),
            "validation-code.hex": ("0x" + code.hex()).encode(),
        }
    manifest = {
        "chainId": spec["id"], "relayChain": args.relay_chain, "paraId": args.para_id,
        "managerUnlockEnabled": args.manager_unlock,
        "aura": args.aura, "auraPublicKeys": ["0x" + account_id(a).hex() for a in args.aura],
        "faucet": args.faucet, "faucetPublicKey": "0x" + account_id(args.faucet).hex(),
        "faucetBaseUnits": str(FAUCET_BALANCE),
        "genesisHash": digest(head), "genesisStateRoot": "0x" + head[33:65].hex(),
        "validationCodeHash": digest(code), "validationCodeBytes": len(code),
        "nodeSha256": node_sha256(node),
        "sha256": {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
    }
    current = node.stat()
    require(node_stat.st_ino == current.st_ino and node_stat.st_mtime_ns == current.st_mtime_ns,
            "Node executable changed during export")
    args.out.mkdir(parents=True, exist_ok=False)
    for name, data in files.items():
        (args.out / name).write_bytes(data)
    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--node", type=Path, required=True, help="Built parachain-template-node")
    parser.add_argument("--relay-chain", default="polkadot", help="Relay ID (default polkadot)")
    parser.add_argument("--para-id", required=True, type=int, help="Assigned parachain ID")
    parser.add_argument("--aura", action="append", required=True,
                        help="Public sr25519 SS58 (42) address, repeat once per collator")
    parser.add_argument("--faucet", required=True, help="Public sr25519 SS58 (42) faucet address")
    parser.add_argument("--bootnode", action="append", required=True,
                        help="Public parachain TCP multiaddress including /p2p/peer-id, repeatable")
    parser.add_argument(
        UNLOCK_FLAG, action="store_true", dest="manager_unlock",
        help="Polkadot only, off by default. Authorize one runtime attempt to unlock the relay "
             "manager at block 2, spending up to 0.01 DOT from the parachain sovereign account. "
             "The unlocked manager can replace the head, schedule upgrades, lock, swap or "
             "deregister the chain. Review PUBLIC-LAUNCH.md before enabling.",
    )
    parser.add_argument("--out", type=Path, required=True, help="Fresh output directory")
    args = parser.parse_args()
    try:
        print(json.dumps(export(args), indent=2))
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
