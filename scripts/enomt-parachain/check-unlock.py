"""Read-only Polkadot relay checks for this demo's one-shot manager unlock.

No signing or submission. See check-unlock.md for the four independent stages.
"""
import argparse
import ctypes
import ctypes.util
import hashlib
import importlib.util
import json
from pathlib import Path
import time


def sibling(filename):
    spec = importlib.util.spec_from_file_location("helper", Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


public = sibling("verify-public.py")
genesis = sibling("public-genesis.py")
scale = public.binding
require = scale.require

# Only this release's call indices, AccountInfo layout, event indices and fee asset are supported.
SPEC = 2_007_002
CODE = "0x940b42cf86ff353d581cfe808c128028897e5dd1cbe000a3bd32afea97eac864"
ED = 10_000_000_000
CAP = 100_000_000
REHEARSAL = 2034


def hexstr(data):
    return "0x" + data.hex()


def ss58(public_key):
    """Format-0 Polkadot AccountId32, including any leading zeroes."""
    payload = b"\0" + public_key
    raw = payload + hashlib.blake2b(b"SS58PRE" + payload).digest()[:2]
    number = int.from_bytes(raw, "big")
    address = ""
    while number:
        number, digit = divmod(number, 58)
        address = genesis.BASE58[digit] + address
    return "1" * (len(raw) - len(raw.lstrip(b"\0"))) + address


def unlock_message(para_id):
    """Independent SCALE vector for manager_unlock.rs. Encoded for the relay's context."""
    require(2000 <= para_id < 2**32, "Expected a public non-system para ID")
    location = bytes.fromhex("000100") + scale.compact_encode(para_id)
    dot = bytes.fromhex("000000") + scale.compact_encode(CAP)
    call = bytes([70, 4]) + para_id.to_bytes(4, "little")
    instructions = [
        bytes([0, 4]) + dot,                          # WithdrawAsset
        bytes([19]) + dot + bytes([0]),              # BuyExecution Unlimited
        bytes([6, 0, 0, 24]) + call,                 # Transact Native, no fallback weight
        bytes([20]),                                 # RefundSurplus
        bytes([13, 1, 2, 4]) + location,             # DepositAsset AllCounted(1)
        bytes([32, 0]),                              # ExpectTransactStatus Success
    ]
    program = scale.compact_encode(len(instructions)) + b"".join(instructions)
    return b"\x05" + location, b"\x05" + program


def storage_keys(para, account):
    library = ctypes.util.find_library("xxhash")
    require(library, "Install libxxhash on Linux or WSL")
    xxhash = ctypes.CDLL(library).XXH64
    xxhash.argtypes = (ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint64)
    xxhash.restype = ctypes.c_uint64

    def h64(data, seed=0):
        return xxhash(data, len(data), seed).to_bytes(8, "little")

    def h128(data):
        return h64(data) + h64(data, 1)

    def key(pallet, item):
        return hexstr(h128(pallet) + h128(item) + h64(para) + para)

    account_hash = hashlib.blake2b(account, digest_size=16).digest()
    return {
        "timestamp": hexstr(h128(b"Timestamp") + h128(b"Now")),
        "account": genesis.ACCOUNT + (account_hash + account).hex(),
        "registration": key(b"Registrar", b"Paras"),
        "lifecycle": key(b"Paras", b"ParaLifecycles"),
        "code": key(b"Paras", b"CurrentCodeHash"),
        "head": key(b"Paras", b"Heads"),
    }


def read_bundle(path, para_id):
    manifest = json.loads(scale.read_file(path, 64 * 1024))
    require(manifest["relayChain"] == "polkadot" and manifest["paraId"] == para_id,
            "Registration bundle does not match Polkadot and the selected ID")
    require(manifest["managerUnlockEnabled"] is True, "Genesis manager unlock must be enabled")

    def read(name):
        data = scale.read_file(path.parent / name, 12 * 1024 * 1024)
        require(hashlib.sha256(data).hexdigest() == manifest["sha256"][name],
                "Bundle hash mismatch for " + name)
        return data

    raw = json.loads(read("raw.json"))
    spec = json.loads(read("spec.json"))
    genesis.check_raw(raw, spec)
    top = raw["genesis"]["raw"]["top"]
    require(raw["relay_chain"] == "polkadot" and top[genesis.MANAGER_UNLOCK] == "0x01"
            and scale.unhex(top[genesis.PARA_ID]) == para_id.to_bytes(4, "little"),
            "Genesis parameters differ from the manifest")
    code = scale.unhex(read("validation-code.hex").decode().strip())
    head = scale.unhex(read("genesis-head.hex").decode().strip())
    require(code == scale.unhex(top["0x3a636f6465"])
            and scale.block_hash(code) == manifest["validationCodeHash"]
            and len(head) == 98 and head.startswith(bytes(33))
            and scale.block_hash(head) == manifest["genesisHash"], "Wrong validation code or head")
    return manifest


def check_registration(state, stage, manager, manifest):
    info = state["registration"]
    require(info and len(info) in (49, 50), "No valid Registrar.Paras entry for that ID")
    owner = info[:32]
    require(manager in (ss58(owner), hexstr(owner)), "Registrar manager mismatch")
    lock = info[48:]
    require(lock in (b"\0", b"\x01\0"), "Manager locked or unknown lock encoding")
    deposit = int.from_bytes(info[32:48], "little")
    require(deposit > 0, "Expected a nonzero registration deposit")
    result = {"manager": ss58(owner), "deposit_plancks": deposit,
              "registrar_lock": "None" if lock == b"\0" else "Some(false)"}
    if stage == "plan":
        require(state["lifecycle"] is None and state["code"] is None and state["head"] is None,
                "Run plan on a reserved ID before registration")
        return result
    require(state["lifecycle"] == b"\x01", "Expected stable Parathread lifecycle")
    require(state["code"] == scale.unhex(manifest["validationCodeHash"]),
            "Registered validation code hash differs from your manifest")
    head, end = scale.vector(state["head"] or b"", limit=65_536)
    require(end == len(state["head"]) and len(head) >= 98, "Malformed relay HeadData")
    number, _ = scale.compact(head, 32)
    if stage == "preflight":
        require(number == 0 and scale.block_hash(head) == manifest["genesisHash"],
                "Expected the exact genesis head before the first candidate")
    else:
        require(number >= 2 and lock == b"\x01\0",
                "Wait for block 2 and explicit Some(false) on the finalized relay")
    return dict(result, head_number=number, head_hash=scale.block_hash(head),
                validation_code_hash=manifest["validationCodeHash"])


def simulate(call, para, account, location, xcm):
    weight = call("XcmPaymentApi_query_xcm_weight", xcm)
    require(weight[:1] == b"\0", "Relay rejected XCM weight query")
    time, offset = scale.compact(weight, 1)
    size, end = scale.compact(weight, offset)
    require(time and size and end == len(weight), "Unexpected XCM weight")
    # VersionedAssetId::V5(Here)
    encoded = call("XcmPaymentApi_query_weight_to_asset_fee", weight[1:] + b"\x05\0\0")
    require(len(encoded) == 17 and encoded[0] == 0, "Relay rejected fee query")
    fee = int.from_bytes(encoded[1:], "little")
    require(0 < fee < CAP, "Fee consumes the full 0.01 DOT cap or exceeds it")
    result = call("DryRunApi_dry_run_xcm", location + xcm)
    # Result::Ok, Outcome::Complete, exact weight, three balance events and no forward.
    expected = (b"\0" + weight + b"\x0c\x05\x08" + account + CAP.to_bytes(16, "little")
                + b"\x05\x07" + account + (CAP - fee).to_bytes(16, "little"))
    require(result.startswith(expected), "Unlock dry run failed or emitted unexpected events")
    # ToAuthor resolves the fee to the author when possible, otherwise drops the credit.
    # Both paths must account for exactly the quoted fee and end with an empty XCM list.
    event = result[len(expected):]
    amount = fee.to_bytes(16, "little") + b"\0"
    credited = (event[:2] == b"\x05\x07" and event[2:34] not in (bytes(32), account)
                and event[34:] == amount)
    require(credited or event == b"\x05\x0d" + amount, "Unexpected relay fee or forwarding")
    # The exact same message with the wrong native origin ID as target must fail the
    # final ExpectTransactStatus instruction. No persistent state changes in either run.
    call_bytes = b"\x46\x04" + para
    wrong = xcm.replace(call_bytes, b"\x46\x04" + bytes(4), 1)
    negative = call("DryRunApi_dry_run_xcm", location + wrong)
    require(negative.startswith(b"\0\x01" + weight[1:] + b"\x05\x16"),
            "Wrong-ID dry run did not return Incomplete at ExpectTransactStatus")
    return {"weight": [time, size], "fee_plancks": fee, "dry_run": hexstr(result),
            "wrong_id_rejected": True, "xcm": hexstr(xcm), "origin": hexstr(location)}


def inspect(args):
    rehearsal = args.stage == "rehearsal"
    if rehearsal:
        require(args.para_id is None and not args.manager, "Rehearsal uses a fixed reference ID")
    else:
        require(args.manager and args.para_id, "Supply --para-id and the public --manager")
    para_id = REHEARSAL if rehearsal else args.para_id
    location, xcm = unlock_message(para_id)
    para = para_id.to_bytes(4, "little")
    account = b"para" + para + bytes(24)
    manifest = None
    if args.stage in ("preflight", "confirmed"):
        require(args.manifest, "Supply --manifest from the reviewed registration bundle")
        manifest = read_bundle(args.manifest, para_id)
    relays = args.relay or public.RELAYS
    block, header = public.relay_anchor(relays, public.POLKADOT, None)

    def agreed(method, *params):
        first, second = [public.rpc(url, method, *params, block) for url in relays]
        require(first == second, f"Relay RPCs disagree on {method}")
        return first

    def call(name, data):
        return scale.unhex(agreed("state_call", name, hexstr(data)))

    version = agreed("state_getRuntimeVersion")
    require(version["specName"] == "polkadot" and version["specVersion"] == SPEC
            and agreed("state_getStorageHash", "0x3a636f6465") == CODE,
            "Relay runtime changed. Stop and revalidate the message and all pins")
    require(call("LocationToAccountApi_convert_location", location) == b"\0" + account,
            "Relay sovereign account mismatch")
    keys = storage_keys(para, account)
    rows = agreed("state_queryStorageAt", list(keys.values()))
    require(len(rows) == 1 and rows[0]["block"] == block, "Wrong storage anchor")
    values = dict(rows[0]["changes"])
    require(len(values) == len(rows[0]["changes"]) == len(keys), "Incomplete relay storage")
    state = {k: scale.unhex(values[v]) if values[v] is not None else None
             for k, v in keys.items()}
    require(state["timestamp"] and len(state["timestamp"]) == 8, "Missing relay timestamp")
    timestamp = int.from_bytes(state["timestamp"], "little")
    require(-30 <= time.time() - timestamp / 1000 <= 180,
            "Stale or future relay timestamp. Check the RPCs and local clock")
    data = bytes(80) if state["account"] is None else state["account"]
    require(len(data) == 80, "Unknown System.Account layout")
    free = int.from_bytes(data[16:32], "little")
    frozen = int.from_bytes(data[48:64], "little")
    result = {"stage": args.stage, "relay_height": int(header["number"], 16),
              "relay_hash": block, "relay_spec": SPEC, "relay_code": CODE, "para_id": para_id,
              "relay_timestamp_ms": timestamp, "confirmed_unlocked": False}
    if not rehearsal:
        result.update(check_registration(state, args.stage, args.manager, manifest))
        result.update(sovereign=ss58(account), sovereign_id=hexstr(account),
                      free_plancks=free, required_free_plancks=max(ED, frozen) + CAP)
    if args.stage in ("rehearsal", "preflight"):
        require(free >= max(ED, frozen) + CAP, "Sovereign needs free funds above ED and freezes")
        result.update(simulate(call, para, account, location, xcm))
    if args.stage == "confirmed":
        # Simulate manager deregistration without signing or submitting. Expect just
        # Registrar.Deregistered(id), with no local or forwarded XCM.
        origin = b"\0\x01" + state["registration"][:32]
        data = origin + b"\x46\x02" + para + (5).to_bytes(4, "little")
        require(call("DryRunApi_dry_run_call", data) == bytes.fromhex("00000000044601")
                + para + bytes(2), "Manager deregistration dry run failed")
        result.update(confirmed_unlocked=True, manager_deregister_dry_run=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--stage", required=True,
                        choices=["rehearsal", "plan", "preflight", "confirmed"])
    parser.add_argument("--para-id", type=int)
    parser.add_argument("--manager", help="Public Polkadot SS58 address or public 0x AccountId32")
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--relay", action="append", help="Supply twice to override public relays")
    parser.add_argument("--out", type=Path, required=True, help="Fresh evidence JSON file")
    args = parser.parse_args()
    try:
        result = inspect(args)
        report = json.dumps(result, indent=2)
        with args.out.open("x", encoding="utf8") as out:
            out.write(report + "\n")
        print(report)
    except (ValueError, TypeError, KeyError, OSError, OverflowError) as error:
        parser.exit(1, f"Manager unlock check failed: {error}\n")


if __name__ == "__main__":
    main()
