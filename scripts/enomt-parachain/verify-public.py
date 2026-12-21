"""Read-only relay and e-NOMT proof check for a funded demo account.

Two relay RPCs must agree on the finalized anchor. Supply --anchor from a trusted
light client for an independent pin. This tool does not check GRANDPA signatures.
Use --offline DIR with a pinned --anchor to replay a saved bundle without RPCs.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import secrets
import subprocess
import urllib.parse
import urllib.request

spec = importlib.util.spec_from_file_location(
    "binding", Path(__file__).with_name("bind-pvf-inputs.py"))
binding = importlib.util.module_from_spec(spec)
spec.loader.exec_module(binding)
require = binding.require

POLKADOT = "0x91b171bb158e2d3848fa23a9f1c25182fb8e20313b2c1eb49219da7a70ce90c3"
RELAYS = ["https://rpc.polkadot.io", "https://polkadot-rpc.n.dwellir.com"]
LIMIT = 2 * 1024 * 1024


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("RPC redirects are disabled")


def endpoint(url):
    parts = urllib.parse.urlsplit(url)
    local = parts.hostname in ("localhost", "::1", "127.0.0.1")
    require(parts.hostname and parts.username is None and not parts.query and not parts.fragment,
            "Use an RPC URL without credentials, query or fragment")
    require(parts.scheme == "https" or (local and parts.scheme == "http"),
            "HTTPS is required outside loopback")
    return parts.hostname.rstrip("."), parts.port if local else None


def rpc(url, method, *params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    request = urllib.request.Request(url, body, {
        "Content-Type": "application/json", "User-Agent": "e-NOMT-public-verifier/1",
    })
    with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as response:
        raw = response.read(LIMIT + 1)
    require(len(raw) <= LIMIT, "Oversized RPC response")
    data = json.loads(raw)
    require(isinstance(data, dict) and data.get("jsonrpc") == "2.0" and data.get("id") == 1
            and "result" in data and "error" not in data, f"{method} failed or invalid JSON-RPC")
    return data["result"]


def is_hash(value):
    return isinstance(value, str) and re.fullmatch(r"0x[0-9a-f]{64}", value) is not None


def check_header(value, block):
    require(is_hash(block), "Invalid block hash")
    require(value and is_hash(value["stateRoot"]), "Missing header or state root")
    require(binding.block_hash(binding.header_bytes(value)) == block,
            "Header does not hash to the requested block")
    return value


def header(url, block):
    require(is_hash(block), "Invalid block hash")
    return check_header(rpc(url, "chain_getHeader", block), block)


def relay_anchor(relays, genesis, pin):
    require(len(relays) == 2 and endpoint(relays[0]) != endpoint(relays[1]),
            "Choose two distinct relay providers")
    require(pin is None or is_hash(pin), "Invalid finalized relay block pin")
    heights = []
    for url in relays:
        require(rpc(url, "chain_getBlockHash", 0) == genesis, "Wrong relay genesis")
        finalized = header(url, rpc(url, "chain_getFinalizedHead"))
        heights.append(int(finalized["number"], 16))
    height = min(heights)
    if pin is not None:
        height = int(header(relays[0], pin)["number"], 16)
        require(height <= min(heights), "Pinned relay block is above reported finality")
    first, second = [rpc(url, "chain_getBlockHash", height) for url in relays]
    require(first == second and (pin is None or first == pin), "Finalized relay hashes disagree")
    anchor = header(relays[0], first)
    require(int(anchor["number"], 16) == height, "Relay height mismatch")
    return first, anchor


def helper(binary, *args, stdin="", reject=False):
    result = subprocess.run([str(binary), *args], input=stdin, text=True,
                            capture_output=True, timeout=30)
    if reject:
        require(result.returncode == 1, "Verifier did not reject a negative control cleanly")
    else:
        require(result.returncode == 0, f"{binary.name} failed: {result.stderr[:240]}")
    return result.stdout.strip()


def saved_file(path):
    require(path.is_file() and not path.is_symlink(), f"Expected regular file {path.name}")
    return binding.read_file(path, LIMIT)


def verify(args):
    require(0 < args.para_id < 2**32 and args.min_height > 0, "Invalid para ID or minimum height")
    require(all(is_hash(v) for v in (args.genesis, args.relay_genesis, args.code_hash)),
            "Pins must be 0x-prefixed lowercase 32-byte hex hashes")
    account = args.account
    if args.offline is not None:
        require(is_hash(args.anchor), "Offline verification requires a pinned --anchor")
        require(not args.relay and args.rpc is None and args.out is None,
                "Offline replay does not accept --rpc, --relay or --out")
        out = args.offline
        saved = json.loads(saved_file(out / "result.json"))
        require(isinstance(saved, dict), "Invalid result record")
        if account is None:
            account = saved["account"]
    else:
        require(args.rpc and args.out and account, "Supply --rpc, --out and --account")
        endpoint(args.rpc)
        relays = args.relay or RELAYS
        out, saved = args.out, None
        out.mkdir(parents=True, exist_ok=False)
    require(isinstance(account, str) and 0 < len(account) <= 64, "Invalid account")
    relay_tool = args.bin_dir / "enomt-relay-proof"
    nomt_tool = args.bin_dir / "enomt-para-proof"
    tx_tool = args.bin_dir / "enomt-para-tx"
    account_key = helper(tx_tool, "account-key", account)
    para_id = str(args.para_id)
    keys = helper(relay_tool, para_id).splitlines()
    require(len(keys) == 2 and keys[0] == helper(tx_tool, "relay-head-key", para_id),
            "Inconsistent relay storage keys")

    # Authenticate the head and *current* code hash in the standard relay trie.
    if saved is None:
        anchor, relay = relay_anchor(relays, args.relay_genesis, args.anchor)
        proof = rpc(relays[0], "state_getReadProof", keys, anchor)
        require(proof["at"] == anchor, "Expected a standard relay trie proof at the selected block")
        nodes = proof["proof"]
    else:
        anchor = args.anchor
        relay = check_header(json.loads(saved_file(out / "relay-header.json")), anchor)
        nodes = saved_file(out / "relay-proof.txt").decode("ascii").splitlines()
    require(isinstance(nodes, list) and 0 < len(nodes) <= 512,
            "Expected a standard relay trie proof at the selected block")
    require(all(isinstance(n, str) and re.fullmatch(r"0x[0-9a-f]+", n) for n in nodes),
            "Invalid relay proof nodes")
    lines = "\n".join(nodes) + "\n"
    wrapped = binding.unhex(helper(relay_tool, para_id, relay["stateRoot"], args.code_hash,
                                    stdin=lines))
    head, end = binding.vector(wrapped, limit=65536)
    require(end == len(wrapped), "Trailing relay HeadData")
    block = binding.block_hash(head)
    if saved is None:
        require(rpc(args.rpc, "chain_getBlockHash", 0) == args.genesis, "Wrong parachain genesis")
        para = header(args.rpc, block)
    else:
        para = check_header(json.loads(saved_file(out / "para-header.json")), block)
    require(binding.header_bytes(para) == head, "Parachain header differs from relay commitment")
    height = int(para["number"], 16)
    require(height >= args.min_height, "Parachain is below the minimum height")

    root = para["stateRoot"]
    witness = out / "witness.json"
    if saved is None:
        require(rpc(args.rpc, "chain_getBlockHash", height) == block,
                "Follower canonical hash differs")
        # Pick an unpredictable challenge only after selecting the relay-committed state.
        missing = "0x" + secrets.token_hex(32)
        value = rpc(args.rpc, "state_getStorage", account_key, block)
        read = rpc(args.rpc, "state_getReadProof", [account_key, missing], block)
        require(read["at"] == block and isinstance(read["proof"], dict)
                and set(read["proof"]) == {"Nomt"}, "Expected a block-bound e-NOMT witness")
        witness.write_text(json.dumps(read["proof"]["Nomt"], separators=(",", ":")), encoding="ascii")
    else:
        missing, value = saved["absence_key"], saved["account_value"]
        require(is_hash(missing), "Invalid absence challenge")
        saved_file(witness)  # Check file type and size before handing it to the native verifier.
    require(isinstance(value, str) and re.fullmatch(r"0x(?:[0-9a-f]{2}){32,256}", value),
            "Fund this account first or select a recent retained block")
    for key, expected in ((account_key, value), (missing, "absent")):
        require(helper(nomt_tool, root, key, expected, str(witness)) == "verified",
                "Missing e-NOMT confirmation")
    changed = bytearray(binding.unhex(root))
    changed[0] ^= 1
    helper(nomt_tool, "0x" + changed.hex(), account_key, value, str(witness), reject=True)
    helper(nomt_tool, root, account_key, "0x00", str(witness), reject=True)
    result = {
        "passed": True, "relay_genesis": args.relay_genesis, "relay_hash": anchor,
        "relay_height": int(relay["number"], 16), "relay_state_root": relay["stateRoot"],
        "anchor_pinned": args.anchor is not None, "relay_keys": keys, "para_id": args.para_id,
        "validation_code_hash": args.code_hash, "genesis": args.genesis,
        "para_hash": block, "para_height": height, "state_root": root,
        "account": account, "account_key": account_key, "account_value": value,
        "free_base_units": str(int.from_bytes(binding.unhex(value)[16:32], "little")),
        "absence_key": missing, "wrong_root_and_value_rejected": True,
    }
    if saved is not None:
        # A replay always requires an external pin, even when capture used two RPCs only.
        require(type(saved["anchor_pinned"]) is bool, "Invalid capture pin flag")
        captured = dict(result, anchor_pinned=saved["anchor_pinned"])
        require(json.dumps(captured, sort_keys=True) == json.dumps(saved, sort_keys=True),
                "Recorded result differs from verified proof or supplied pins")
        return dict(result, offline=True)
    (out / "relay-proof.txt").write_text(lines, encoding="ascii")
    for filename, data in (("relay-header", relay), ("para-header", para), ("result", result)):
        (out / f"{filename}.json").write_text(json.dumps(data, indent=2) + "\n", encoding="ascii")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", type=Path, default=Path.home() / ".cache/enomt-parachain/bin")
    parser.add_argument("--offline", type=Path, help="Existing evidence directory to replay")
    parser.add_argument("--out", type=Path, help="Fresh evidence directory for online checks")
    parser.add_argument("--rpc", help="Parachain HTTPS endpoint")
    parser.add_argument("--relay", action="append", help="Supply twice to override Polkadot RPCs")
    parser.add_argument("--relay-genesis", default=POLKADOT)
    parser.add_argument("--anchor", help="Independently authenticated finalized relay block hash")
    parser.add_argument("--para-id", type=int, required=True)
    parser.add_argument("--genesis", required=True, help="Pinned parachain genesis hash")
    parser.add_argument("--code-hash", required=True, help="Pinned validation code Blake2-256")
    parser.add_argument("--account", help="Funded SS58 account, prefix 42 (optional offline)")
    parser.add_argument("--min-height", type=int, default=1)
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args), indent=2))
    except (ValueError, TypeError, KeyError, OSError, RecursionError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Verification failed: {error}\n")


if __name__ == "__main__":
    main()
