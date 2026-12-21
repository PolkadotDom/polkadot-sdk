"""Check the saved local relay and e-NOMT proofs offline. Optionally execute the PVF."""
import argparse
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[1] / "scripts/enomt-parachain"
# This is a fixed local fixture. Authenticate live relay anchors independently.
ANCHOR = "0x92a0a73c57d66156d3989241b9ccfedd53fa93ce9f1994cd4cc1a1d554032061"
CODE = "0x2f9b25a074da7b6c78af8f32566bb6666da7870b88f3d3c3fe0f25cde3421e83"
RECIPIENT = "5CJqu6eibmyxKwrmG296ZC7DtQ8JY99euUGvMNTvAK71MD9T"


def load(path):
    return json.loads((HERE / path).read_bytes())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", required=True, type=Path)
    parser.add_argument("--pvf", action="store_true", help="Also run enomt-pvf-check")
    args = parser.parse_args()
    for row in (HERE / "SHA256SUMS").read_text().splitlines():
        digest, name = row.split("  ", 1)
        source = (HERE / name).resolve(strict=True)
        require(source.is_relative_to(HERE), "File outside the evidence directory")
        require(hashlib.sha256(source.read_bytes()).hexdigest() == digest, name)
    spec = importlib.util.spec_from_file_location("qualification", SCRIPTS / "qualify-network.py")
    q = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(q)
    q.compare_builds(load("build-before.json"), load("build-after.json"))
    binding = load("pvf-inputs/binding.json")
    q.validate_pvf(load("pvf-result.json"), binding)
    receipt = load("faucet.json")["transfer"]
    require(receipt["account"] == RECIPIENT and receipt["freeBaseUnits"] == "100000000000",
            "Wrong transfer or amount")
    command = [sys.executable, "-B", SCRIPTS / "verify-public.py", "--bin-dir", args.bin_dir,
               "--offline", HERE / "community", "--para-id", "1000", "--anchor", ANCHOR,
               "--code-hash", CODE, "--relay-genesis", "0x4c65eff48dfce76ba0dc7d785f3c09e303afe575abfdbb0c723b2b89dcb7b39e",
               "--genesis", "0x2583add6713d6196faedf3a7d66d4186d52f65fb3e67f466bc3efa63817d57cd", "--account", RECIPIENT,
               "--min-height", str(receipt["height"])]
    result = json.loads(subprocess.check_output(command))
    require(result["offline"] and result["passed"] and result["wrong_root_and_value_rejected"]
            and result["free_base_units"] == receipt["freeBaseUnits"], "Proof mismatch")
    print("Verified relay block", result["relay_height"], "and parachain block", result["para_height"])
    print("Verified 0.1 UNIT, absence and negative controls at", result["state_root"], flush=True)
    if args.pvf:
        with tempfile.TemporaryDirectory() as tmp:
            wasm = Path(tmp) / "validation.wasm"
            replay = Path(tmp) / "result.json"
            data = gzip.decompress((HERE / "pvf-inputs/registered-validation.wasm.gz").read_bytes())
            require("0x" + hashlib.blake2b(data, digest_size=32).hexdigest() == CODE,
                    "Validation Wasm differs from the relay commitment")
            wasm.write_bytes(data)
            subprocess.run([args.bin_dir / "enomt-pvf-check", wasm,
                            HERE / "pvf-inputs/candidate-2.pov", replay], check=True)
            q.validate_pvf(json.loads(replay.read_bytes()), binding)
            print("Verified candidate 2 and all twelve Wasm rejections")


if __name__ == "__main__":
    main()
