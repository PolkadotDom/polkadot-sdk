"""Read-only Polkadot registration reserve and one new bulk region at finalized state.

Both providers must agree. This is an indicative price without GRANDPA verification.
The optional manager unlock budget is separate. Nothing is signed or submitted.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import re
import struct
import time
import urllib.request


# https://github.com/polkadot-fellows/runtimes/releases/tag/v2.7.2
# Review SCALE layouts, constants and runtime pricing again before changing these pins.
VERSION = 2_007_002
RELAY = "polkadot"
CORETIME = "coretime-polkadot"
PROVIDERS = {
    RELAY: ("https://rpc.polkadot.io", "https://polkadot-rpc.n.dwellir.com"),
    CORETIME: ("https://polkadot-coretime-rpc.polkadot.io",
               "https://coretime-polkadot-rpc.n.dwellir.com"),
}
GENESIS = {
    RELAY: "0x91b171bb158e2d3848fa23a9f1c25182fb8e20313b2c1eb49219da7a70ce90c3",
    CORETIME: "0xefb56e30d9b4a24099f88820987d0f45fb645992416535d87650d98e00f46fc4",
}
CODE = {
    RELAY: "0x940b42cf86ff353d581cfe808c128028897e5dd1cbe000a3bd32afea97eac864",
    CORETIME: "0x9029758fd8b1d59b4b264b6a77e20ad659d407b57fae4f4e7920aa1508c298f6",
}
# Twox128(pallet) || Twox128(item). Timestamp.Now is read on both chains.
TIMESTAMP = "0xf0c365c3cf59d671eb72da0e7a4113c49f1f0515f462cdcf84e0f1d6045dfcbb"
STORAGE = {
    RELAY: {
        "Configuration.ActiveConfig":
            "0x06de3d8a54d27e44a9d5ce189618f22db4b49d95320d9021994c850f25b8e385",
    },
    CORETIME: {
        "Broker.SaleInfo": "0x4dcb50595177a3177648411a42aca0f5105ad1cd2cda4c983ad52e885a7f9c78",
        "Broker.Status": "0x4dcb50595177a3177648411a42aca0f5110aa6fa7f83797fefbe0e3484c3cd9f",
        "ParachainSystem.LastRelayChainBlockNumber":
            "0x45323df7cc47150b3930e2666b0aa313a2bca190d36bd834cc73a38fc213ecbd",
    },
}
# v2.7.2 metadata constants in plancks and relay blocks.
DOT = 10_000_000_000
PARA_DEPOSIT = 100 * DOT
DATA_DEPOSIT_PER_BYTE = 10_000_000
TIMESLICE_PERIOD = 80


def require(ok, message):
    if not ok:
        raise ValueError(message)


def dot(plancks):
    return f"{plancks // DOT}.{plancks % DOT:010d}".rstrip("0").rstrip(".")


def region_limit(value):
    if not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,10})?", value) or not Decimal(value):
        raise argparse.ArgumentTypeError("Use a positive DOT amount with at most ten decimals")
    return int(Decimal(value) * DOT)


def budget(registration, sale, relay, maximum=None):
    """Quote only. A falling price offers no inventory guarantee."""
    reserved = int(Decimal(registration["total_reserved_dot"]) * DOT)
    current = sale["one_region_spend_dot"]
    combined = (reserved + int(Decimal(current) * DOT)) if current is not None else None
    anchor = datetime.fromisoformat(relay["time_utc"])

    def estimated(block):
        return (anchor + timedelta(seconds=6 * (block - relay["height"]))).isoformat()

    plan = {
        "reserve_plus_purchase_dot": dot(combined) if combined is not None else None,
        "with_optional_unlock_funding_dot":
            dot(combined + 101 * DOT // 100) if combined is not None else None,
        "excludes": "Additional fees, account minimums and hosting",
        "estimated_start_utc": estimated(sale["region_start_block"]),
        "estimated_end_exclusive_utc": estimated(sale["region_end_block_exclusive"]),
        "timing": "Assumes six seconds per relay block. Use finalized heights for scheduling.",
    }
    if maximum is None:
        return plan
    floor = int(Decimal(sale["floor_dot_if_available"]) * DOT)
    start, end = sale["sale_opens_after_block"], sale["floor_at_block"]
    first = None
    if maximum >= floor and sale["unsold"]:
        low, high = start + 1, end
        while low < high:
            middle = (low + high) // 2
            if price(floor, middle - start, end - start) <= maximum:
                high = middle
            else:
                low = middle + 1
        first = max(low, sale["relay_parent"])
    plan.update(maximum_region_dot=dot(maximum), maximum_region_plancks=str(maximum),
                affordable_now=current is not None and int(Decimal(current) * DOT) <= maximum,
                earliest_at_cap_if_unsold=first,
                estimated_at_cap_utc=estimated(first) if first is not None else None)
    return plan


def decode_hex(value):
    require(isinstance(value, str) and re.fullmatch("0x[0-9a-fA-F]+", value),
            "Missing or malformed hex data")
    return bytes.fromhex(value[2:])


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("Unexpected RPC redirect")


def rpc(url, *calls):
    batch = [{"jsonrpc": "2.0", "id": i, "method": call[0], "params": call[1:]}
             for i, call in enumerate(calls)]
    request = urllib.request.Request(url, json.dumps(batch).encode(), {
        "Content-Type": "application/json", "User-Agent": "e-NOMT-bulk-quote/1",
    })
    with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as stream:
        raw = stream.read(128 * 1024 + 1)
    require(len(raw) <= 128 * 1024, "Unexpectedly large RPC response")
    items = json.loads(raw)
    require(isinstance(items, list) and len(items) == len(batch), f"Missing replies from {url}")
    results = {}
    for item in items:
        require(isinstance(item, dict) and item.get("jsonrpc") == "2.0" and "result" in item
                and "error" not in item and type(item.get("id")) is int
                and item["id"] in range(len(batch)) and item["id"] not in results,
                f"Invalid RPC response from {url}")
        results[item["id"]] = item["result"]
    return [results[i] for i in range(len(batch))]


def snapshot(chain):
    urls = PROVIDERS[chain]
    heads = []
    for url in urls:
        genesis, head = rpc(url, ("chain_getBlockHash", 0), ("chain_getFinalizedHead",))
        require(genesis == GENESIS[chain] and len(decode_hex(head)) == 32,
                f"Wrong genesis or invalid finalized hash on {url}")
        header, = rpc(url, ("chain_getHeader", head))
        heads.append((int(header["number"], 16), head))
    height, anchor = min(heads)
    records = []
    for url in urls:
        block, version, code, timestamp, *state = rpc(
            url, ("chain_getBlockHash", height), ("state_getRuntimeVersion", anchor),
            ("state_getStorageHash", "0x3a636f6465", anchor),  # :code
            ("state_getStorage", TIMESTAMP, anchor),
            *(("state_getStorage", key, anchor) for key in STORAGE[chain].values()))
        require(block == anchor, f"{chain} providers disagree about finalized hash")
        require(version["specName"] == chain and version["specVersion"] == VERSION
                and code == CODE[chain], f"Unsupported {chain} runtime. Recheck deployed code.")
        records.append((timestamp, state))
    require(records[0] == records[1], f"{chain} providers disagree about stored values")
    stamp, = struct.unpack("<Q", decode_hex(records[0][0]))
    require(-60 <= time.time() - stamp / 1000 <= 300, f"Stale {chain} quote or clock mismatch")
    return {
        "height": height, "hash": anchor, "runtime_code": CODE[chain], "version": VERSION,
        "genesis": GENESIS[chain], "spec_name": chain,
        "time_utc": datetime.fromtimestamp(stamp / 1000, timezone.utc).isoformat(),
        "providers": urls,
    }, dict(zip(STORAGE[chain], map(decode_hex, records[0][1]), strict=True))


def price(floor, elapsed, leadin):
    # pallet-broker 0.31.0, sale_price and CenterTargetPrice::leadin_factor_at.
    # FixedU64::from_rational rounds to nearest, ties down. Final mul_int truncates.
    scale = 1_000_000_000
    progress = (min(elapsed, leadin) * scale + (leadin - 1) // 2) // leadin
    base, slope = (100, 180) if progress <= scale // 2 else (19, 18)
    return (base * scale - slope * progress) * floor // scale


def bulk(state):
    data = state["Broker.SaleInfo"]
    require(len(data) in (45, 61) and data[38] in (0, 1) and len(data) == 45 + data[38] * 16,
            "Unsupported Broker.SaleInfo encoding")
    start, leadin, raw_floor, begin, end, ideal, offered, first = struct.unpack_from(
        "<II16sIIHHH", data)
    floor = int.from_bytes(raw_floor, "little")
    sold, index = struct.unpack_from("<HI", data, len(data) - 6)
    count, _, _, committed, _ = struct.unpack("<HIIII", state["Broker.Status"])
    now, = struct.unpack("<I", state["ParachainSystem.LastRelayChainBlockNumber"])
    require(sold <= offered and ideal <= offered and first + offered <= count
            and bool(offered) == bool(data[38]),
            "Inconsistent broker inventory")
    require(0 < leadin and floor >= 10 * DOT and committed < begin < end
            and max(start, now) < begin * TIMESLICE_PERIOD, "Inconsistent broker schedule")
    open_sale = now > start and sold < offered
    return {
        "sale": index, "relay_parent": now, "offered": offered, "sold": sold,
        "unsold": offered - sold, "available_now": offered - sold if open_sale else 0,
        "sale_opens_after_block": start, "floor_at_block": start + leadin,
        "floor_dot_if_available": dot(floor),
        "one_region_spend_dot": dot(price(floor, now - start, leadin)) if open_sale else None,
        "region_start_timeslice": begin, "region_end_timeslice_exclusive": end,
        "region_start_block": begin * TIMESLICE_PERIOD,
        "region_end_block_exclusive": end * TIMESLICE_PERIOD,
    }


def artifact(path, maximum):
    require(path.is_file(), f"Expected a file at {path}")
    with path.open("rb") as stream:
        raw = stream.read(maximum * 2 + 5)
    require(len(raw) < maximum * 2 + 5, "Artifact too large")
    return decode_hex(raw.decode("ascii").strip()) if raw.startswith(b"0x") else raw


def reserve(config, head=None, code=None):
    # polkadot-runtime-common 35.0.0, paras_registrar::validate_onboarding_data.
    require(len(config) == 234, "Unsupported Configuration.ActiveConfig encoding")
    max_code, max_head = struct.unpack_from("<II", config)
    require(9 <= max_code <= 5 * 1024**2 and 98 <= max_head <= 1024**2,
            "Unexpected relay size limits")
    header = artifact(head, max_head) if head else bytes(98)
    require(len(header) == 98 and header.startswith(bytes(33)) and header[-1] == 0,
            "Expected the 98-byte e-NOMT genesis header")
    code_len = len(artifact(code, max_code)) if code else None
    require(code_len is None or 9 <= code_len <= max_code, "Code outside registrar size limits")
    additional = DATA_DEPOSIT_PER_BYTE * (max_code + len(header))
    return {
        "head_bytes": len(header), "example_head": head is None, "code_bytes": code_len,
        "max_code_bytes_charged": max_code, "per_byte_dot": dot(DATA_DEPOSIT_PER_BYTE),
        "initial_id_reserve_dot": dot(PARA_DEPOSIT), "additional_reserve_dot": dot(additional),
        "total_reserved_dot": dot(PARA_DEPOSIT + additional),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--head", type=Path, help="genesis-head.hex or binary (default 98 bytes)")
    parser.add_argument("--code", type=Path, help="Also check validation-code.hex or binary size")
    parser.add_argument("--max-region-dot", type=region_limit,
                        help="Estimate when an unsold region reaches this purchase ceiling in DOT")
    args = parser.parse_args()
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            (relay, config), (coretime, state) = pool.map(snapshot, [RELAY, CORETIME])
        sale = bulk(state)
        require(abs(relay["height"] - sale["relay_parent"]) <= 60, "Chain snapshots too far apart")
        registration = reserve(config["Configuration.ActiveConfig"], args.head, args.code)
        print(json.dumps({
            "registration": registration,
            "budget": budget(registration, sale, relay, args.max_region_dot),
            "only_if_manager_unlock_enabled": {
                "sovereign_prefunding_dot": "1.01", "includes_relay_minimum_dot": "1",
                "includes_xcm_fee_cap_dot": "0.01",
                "warning": "Remaining funds can stay inaccessible to this demo.",
            },
            "bulk_coretime": sale, "relay": relay, "coretime": coretime,
            "scope": "Estimate only. Allow for other fees, account minimums and hosting. "
                     "Recheck availability and price in your wallet before signing. "
                     "The registration reserve can stay locked.",
        }, indent=2))
    except (KeyError, OSError, TypeError, ValueError, struct.error) as error:
        parser.exit(1, f"Quote unavailable: {error}\n")


if __name__ == "__main__":
    main()
