"""Bind registered code and one exported PoV to matching finalized local relay RPC.

Read-only RPC and existing key encoder only: no transactions, builds, or node
management. Uses installed libxxhash/libzstd through stdlib ctypes. Full candidate
and witness decoding/validation remains the separate enomt-pvf-check step.
"""
import argparse
import ctypes
import ctypes.util
import hashlib
import json
from pathlib import Path
import subprocess
import time
import urllib.request

MAX_CODE = 10 * 1024 * 1024
MAX_POV = 40 * 1024 * 1024
ZSTD_PREFIX = bytes([82, 188, 83, 118, 70, 219, 142, 5])


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_file(path, limit):
    with Path(path).open("rb") as stream:
        data = stream.read(limit + 1)
    require(len(data) <= limit, "Input exceeds file bound")
    return data


def rpc(port, method, params=None):
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or []}).encode()
    request = urllib.request.Request(f"http://127.0.0.1:{port}", payload, {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=15) as response:
        data = response.read(2 * MAX_CODE + 1025)
    require(len(data) <= 2 * MAX_CODE + 1024, "RPC response exceeds bound")
    result = json.loads(data)
    require("error" not in result, "Read-only RPC returned an error")
    return result["result"]


def unhex(value):
    require(isinstance(value, str) and value.startswith("0x"), "Expected hex RPC value")
    return bytes.fromhex(value[2:])


def compact_encode(value):
    require(0 <= value < 2**32, "Compact value exceeds u32")
    if value < 64:
        return bytes([value << 2])
    if value < 16384:
        return ((value << 2) | 1).to_bytes(2, "little")
    if value < 2**30:
        return ((value << 2) | 2).to_bytes(4, "little")
    return b"\x03" + value.to_bytes(4, "little")


def compact(data, offset=0):
    require(offset < len(data), "Truncated compact value")
    mode = data[offset] & 3
    size = (1, 2, 4)[mode] if mode < 3 else 1 + (data[offset] >> 2) + 4
    require(size <= 5 and offset + size <= len(data), "Invalid compact u32 length")
    encoded = data[offset:offset + size]
    value = int.from_bytes(encoded, "little") >> 2 if mode < 3 else int.from_bytes(encoded[1:], "little")
    require(compact_encode(value) == encoded, "Noncanonical compact encoding")
    return value, offset + size


def vector(data, offset=0, limit=MAX_POV):
    length, offset = compact(data, offset)
    require(length <= limit and offset + length <= len(data), "Invalid bounded SCALE vector")
    return data[offset:offset + length], offset + length


def header_bytes(header):
    fixed = [unhex(header[name]) for name in ("parentHash", "stateRoot", "extrinsicsRoot")]
    require(all(len(value) == 32 for value in fixed), "Malformed header hash field")
    logs = [unhex(value) for value in header["digest"]["logs"]]
    require(len(logs) <= 64 and sum(map(len, logs)) <= 65536, "Header digest exceeds bound")
    return fixed[0] + compact_encode(int(header["number"], 16)) + fixed[1] + fixed[2] + compact_encode(len(logs)) + b"".join(logs)


def block_hash(data):
    return "0x" + hashlib.blake2b(data, digest_size=32).hexdigest()


def agreed_header(hash_value, ports=(9950, 9951)):
    first, second = [rpc(port, "chain_getHeader", [hash_value]) for port in ports]
    require(first is not None and first == second, "Nodes disagree on selected immutable header")
    require(block_hash(header_bytes(first)) == hash_value, "Header bytes do not match requested hash")
    return first


def storage_keys():
    library = ctypes.util.find_library("xxhash")
    require(library is not None, "Installed libxxhash is required")
    xxhash = ctypes.CDLL(library)
    xxhash.XXH64.argtypes = (ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint64)
    xxhash.XXH64.restype = ctypes.c_uint64
    def h64(data, seed=0):
        return xxhash.XXH64(data, len(data), seed).to_bytes(8, "little")
    require(h64(b"").hex() == "99e9d85137db46ef", "XXH64 known vector failed")
    def prefix(name):
        return h64(b"Paras") + h64(b"Paras", 1) + h64(name) + h64(name, 1)
    para = (1000).to_bytes(4, "little")
    suffix = h64(para) + para
    return {"head": prefix(b"Heads") + suffix, "code_hash": prefix(b"CurrentCodeHash") + suffix,
            "code_prefix": prefix(b"CodeByHash")}


def decompress_pov(data):
    if not data.startswith(ZSTD_PREFIX):
        return data
    library = ctypes.util.find_library("zstd")
    require(library is not None, "Installed libzstd is required for compressed PoV")
    zstd = ctypes.CDLL(library)
    zstd.ZSTD_decompress.argtypes = (ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t)
    zstd.ZSTD_decompress.restype = ctypes.c_size_t
    zstd.ZSTD_isError.argtypes = (ctypes.c_size_t,)
    zstd.ZSTD_isError.restype = ctypes.c_uint
    destination = ctypes.create_string_buffer(MAX_POV)
    compressed = data[len(ZSTD_PREFIX):]
    size = zstd.ZSTD_decompress(destination, MAX_POV, compressed, len(compressed))
    require(not zstd.ZSTD_isError(size) and size <= MAX_POV, "Invalid or oversized compressed PoV")
    return destination.raw[:size]


def bind(run, binary, output, number, max_ancestors):
    keys = storage_keys()
    encoded_head_key = "0x" + keys["head"].hex()
    native_key = subprocess.check_output([str(binary / "enomt-para-tx"), "relay-head-key"], text=True).strip()
    require(native_key == encoded_head_key, "Storage-key hashing differs from existing native helper")
    finalized = [rpc(port, "chain_getFinalizedHead") for port in (9945, 9946)]
    heights = [int(rpc(port, "chain_getHeader", [value])["number"], 16) for port, value in zip((9945, 9946), finalized)]
    anchor_number = min(heights)
    anchors = [rpc(port, "chain_getBlockHash", [anchor_number]) for port in (9945, 9946)]
    require(anchors[0] == anchors[1], "Relay finalized anchors disagree")
    anchor = anchors[0]
    agreed_header(anchor, (9945, 9946))
    heads = [unhex(rpc(port, "state_getStorage", [encoded_head_key, anchor])) for port in (9945, 9946)]
    require(heads[0] == heads[1], "Relay-committed parachain heads disagree")
    head, consumed = vector(heads[0], limit=65536)
    require(consumed == len(heads[0]), "Trailing relay HeadData bytes")
    committed_hash = block_hash(head)
    current_hash = committed_hash
    ancestry = []
    for _ in range(max_ancestors):
        current = agreed_header(current_hash)
        if not ancestry:
            require(header_bytes(current) == head, "RPC parachain head differs from relay HeadData")
        height = int(current["number"], 16)
        require(height >= number, "Requested candidate is above finalized parachain head")
        ancestry.append({"hash": current_hash, "header": current})
        if height == number:
            break
        current_hash = current["parentHash"]
    else:
        raise ValueError("Finalized ancestry walk exceeded configured bound")
    candidate_header = current
    candidate_hash = current_hash
    code_hash_key = "0x" + keys["code_hash"].hex()
    code_hashes = [unhex(rpc(port, "state_getStorage", [code_hash_key, anchor])) for port in (9945, 9946)]
    require(len(code_hashes[0]) == 32 and code_hashes[0] == code_hashes[1], "Registered code hashes disagree")
    code_hash = code_hashes[0]
    code_key = "0x" + (keys["code_prefix"] + code_hash).hex()
    encoded_code = unhex(rpc(9945, "state_getStorage", [code_key, anchor]))
    code, consumed = vector(encoded_code, limit=MAX_CODE)
    require(consumed == len(encoded_code), "Trailing registered ValidationCode bytes")
    require(hashlib.blake2b(code, digest_size=32).digest() == code_hash, "Registered code hash mismatch")
    genesis_path = (run / "network/1000/genesis-wasm").resolve(strict=True)
    genesis_export = read_file(genesis_path, 2 * MAX_CODE + 16)
    genesis = unhex(genesis_export.decode().strip()) if genesis_export.startswith(b"0x") else genesis_export
    require(genesis == code, "Live registered code differs from generated genesis Wasm")
    pov_path = (run / "povs" / f"{candidate_hash}_{number}.pov").resolve(strict=True)
    require(pov_path.is_relative_to(run / "povs"), "Selected PoV path escapes run")
    exported = read_file(pov_path, MAX_POV)
    block_data, offset = vector(exported)
    pvd_offset = offset
    parent_head, offset = vector(exported, offset, 65536)
    require(len(exported) - offset == 40, "Malformed or trailing exported PVD")
    relay_parent_number = int.from_bytes(exported[offset:offset + 4], "little")
    relay_parent_root = exported[offset + 4:offset + 36]
    max_pov_size = int.from_bytes(exported[offset + 36:offset + 40], "little")
    require(relay_parent_number <= anchor_number, "Candidate relay parent is beyond finalized anchor")
    relay_parent_hashes = [rpc(port, "chain_getBlockHash", [relay_parent_number]) for port in (9945, 9946)]
    require(relay_parent_hashes[0] == relay_parent_hashes[1], "Candidate relay-parent hashes disagree")
    relay_parent = agreed_header(relay_parent_hashes[0], (9945, 9946))
    require(unhex(relay_parent["stateRoot"]) == relay_parent_root, "Exported PVD relay storage root mismatch")
    historical_hashes = [unhex(rpc(port, "state_getStorage", [code_hash_key, relay_parent_hashes[0]]))
                         for port in (9945, 9946)]
    require(all(value == code_hash for value in historical_hashes), "Registered code differed at candidate relay parent")
    # ParaId(u32) followed by OccupiedCoreAssumption::Included (codec index 0).
    api_input = "0x" + ((1000).to_bytes(4, "little") + b"\x00").hex()
    for port in (9945, 9946):
        actual_pvd = unhex(rpc(port, "state_call", ["ParachainHost_persisted_validation_data", api_input, relay_parent_hashes[0]]))
        require(actual_pvd == b"\x01" + exported[pvd_offset:], "Exported full PVD differs from relay runtime API (Included)")
        actual_code = unhex(rpc(port, "state_call", ["ParachainHost_validation_code_hash", api_input, relay_parent_hashes[0]]))
        require(actual_code == b"\x01" + code_hash, "Validation code hash differs from relay runtime API (Included)")
    require(pvd_offset <= max_pov_size, "Encoded PoV exceeds authenticated max_pov_size")
    require(block_hash(parent_head) == candidate_header["parentHash"], "Exported PVD parent-head hash mismatch")
    require(header_bytes(agreed_header(candidate_header["parentHash"])) == parent_head, "Exported PVD parent head differs from both nodes")
    data = decompress_pov(block_data)
    header_offset = 0
    versioned_prefix = b"VERSIONEDPBD"
    if data.startswith(versioned_prefix):
        version_offset = len(versioned_prefix)
        require(data[version_offset:version_offset + 1] == b"\x01", "Only legacy/V1 block data without V3 scheduling proof is supported")
        count, header_offset = compact(data, version_offset + 1)
        require(count == 1, "Expected exactly one block in exported candidate")
    expected_header = header_bytes(candidate_header)
    require(data[header_offset:header_offset + len(expected_header)] == expected_header,
            "PoV-contained block header differs from finalized candidate; filename alone is insufficient")
    wasm_copy, pov_copy = output / "registered-validation.wasm", output / f"candidate-{number}.pov"
    for path, content in ((wasm_copy, code), (pov_copy, exported)):
        with path.open("xb") as stream:
            stream.write(content)
    return {"passed": True, "relay_anchor": {"hash": anchor, "number": anchor_number},
            "relay_committed_parachain_hash": committed_hash, "candidate_hash": candidate_hash,
            "candidate_number": number, "ancestry": ancestry,
            "storage_keys": {"head": encoded_head_key, "code_hash": code_hash_key, "code": code_key},
            "registered_code_blake2_256": "0x" + code_hash.hex(), "registered_code_bytes": len(code),
            "registered_code_sha256": hashlib.sha256(code).hexdigest(), "genesis_export": str(genesis_path),
            "genesis_export_sha256": hashlib.sha256(genesis_export).hexdigest(), "genesis_code_matches": True,
            "exported_pov_source": str(pov_path), "exported_pov_sha256": hashlib.sha256(exported).hexdigest(),
            "exported_pov_blake2_256": block_hash(exported), "pov_header_matches_finalized_candidate": True,
            "pvd_relay_parent": {"number": relay_parent_number, "hash": relay_parent_hashes[0],
                                 "state_root": "0x" + relay_parent_root.hex(), "max_pov_size": max_pov_size},
            "full_pvd_matches_both_relay_runtime_apis": True, "validation_code_matches_candidate_relay_parent": True,
            "runtime_api_assumption": "Included (codec index 0)", "encoded_pov_bytes": pvd_offset,
            "wasm_file": wasm_copy.name, "pov_file": pov_copy.name,
            "scope": "Input binding via matching local finalized RPC and header ancestry; full PoV/witness validity requires enomt-pvf-check. No independent relay finality proof is claimed."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--bin-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="Fresh evidence directory")
    parser.add_argument("--block", type=int, default=2)
    parser.add_argument("--max-ancestors", type=int, default=4096)
    args = parser.parse_args()
    require(1 <= args.block < 2**32 and 1 <= args.max_ancestors <= 4096, "Invalid block or ancestry bound")
    run, binary, output = args.run.resolve(strict=True), args.bin_dir.resolve(strict=True), args.out.resolve()
    output.mkdir(parents=True, exist_ok=False)
    result = {"passed": False, "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    try:
        result.update(bind(run, binary, output, args.block, args.max_ancestors))
    except Exception as error:
        result["error"] = type(error).__name__ + ": " + str(error)
        raise
    finally:
        with (output / "binding.json").open("x") as stream:
            json.dump(result, stream, indent=2)
            stream.write("\n")
    print(json.dumps({name: result[name] for name in ("passed", "candidate_hash", "registered_code_blake2_256", "wasm_file", "pov_file")}, indent=2))


if __name__ == "__main__":
    main()
