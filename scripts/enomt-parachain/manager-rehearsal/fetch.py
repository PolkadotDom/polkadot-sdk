"""Fetch only the pinned relay Wasm and re-check the public inputs for replay.cjs."""

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("unlock", HERE.parent / "check-unlock.py")
unlock = importlib.util.module_from_spec(spec)
spec.loader.exec_module(unlock)
public = unlock.public
require = unlock.require
public.LIMIT = 4 * 1024 * 1024  # Hex-encoded runtime is larger than the usual proof response.

HEIGHT = 34_405_948
BLOCK = "0x9c059565e6ece08c4376475eabcb9313efefdaabed4312bae361bbefa26f27ac"
HEADS = "0xcd710b30bd2eab0352ddcc26417aa1941b3c252fcb29d88eff4f3de5de4476c3"


def check_snapshot(rpc):
	snapshot = json.loads((HERE / "snapshot.json").read_bytes())
	keys = [k for k in snapshot if "::" not in k]
	for i in range(0, len(keys), 64):
		batch = keys[i:i + 64]
		rows = rpc("state_queryStorageAt", batch, BLOCK)
		require(len(rows) == 1 and rows[0]["block"] == BLOCK, "Wrong storage anchor")
		expected = {k: snapshot[k] for k in batch}
		require(dict(rows[0]["changes"]) == expected, "Storage snapshot mismatch")
	heads = rpc("state_getKeysPaged", HEADS, 128, None, BLOCK)
	require(heads == sorted(k for k in keys if k.startswith(HEADS)), "Unexpected Paras.Heads")
	for k in snapshot:
		if "::" in k:
			prefix, after = k.split("::")
			expected = [] if snapshot[k] is None else [snapshot[k]]
			require(rpc("state_getKeysPaged", prefix, 1, after, BLOCK) == expected,
					"Unexpected next-key result")
	print(f"Matched {len(keys)} storage values, {len(heads)} heads and next-key queries")


def main():
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("--relay", default=public.RELAYS[0], help="Archive RPC endpoint")
	parser.add_argument("--out", required=True, type=Path, help="Fresh local path for relay Wasm")
	args = parser.parse_args()
	public.endpoint(args.relay)
	evidence = json.loads((HERE / "result.json").read_bytes())
	_, message = unlock.unlock_message(evidence["paraId"])
	require(unlock.hexstr(message) == evidence["xcm"], "Preflight and replay messages differ")

	def rpc(method, *params):
		return public.rpc(args.relay, method, *params)

	require(rpc("chain_getBlockHash", 0) == public.POLKADOT, "Wrong relay")
	require(rpc("chain_getBlockHash", HEIGHT) == BLOCK, "Wrong anchor")
	require(int(public.header(args.relay, BLOCK)["number"], 16) == HEIGHT, "Wrong height")
	finalized = public.header(args.relay, rpc("chain_getFinalizedHead"))
	require(int(finalized["number"], 16) >= HEIGHT, "Anchor above reported finality")
	check_snapshot(rpc)
	raw = rpc("state_getStorage", "0x3a636f6465", BLOCK)
	require(isinstance(raw, str) and raw.startswith("0x"), "Missing :code")
	wasm = bytes.fromhex(raw[2:])
	digest = "0x" + hashlib.blake2b(wasm, digest_size=32).hexdigest()
	require(len(wasm) == 1_608_660 and digest == unlock.CODE, "Wrong Wasm")
	with args.out.open("xb") as output:
		output.write(wasm)
	print(f"Verified relay code {digest} at block {HEIGHT}")


if __name__ == "__main__":
	main()
