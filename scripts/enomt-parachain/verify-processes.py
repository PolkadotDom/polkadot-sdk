"""Bind four live nodes and stock-relay secure-mode evidence to one generated run.

Read-only: no RPC, node launch, process signals, or raw argv/key recording. Run
after startup, before network checks, and again after restart qualification.
Worker capability probes remain a separate verify-sandbox.py check.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "enomt"))
from qualification_support import sha256

MARKER = "Running in Secure Validator Mode."
BINARY_NAMES = ("polkadot", "polkadot-prepare-worker", "polkadot-execute-worker", "parachain-template-node")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def primary(argv):
    return argv[:argv.index("--")] if "--" in argv else argv


def values(argv, flag):
    found = []
    for index, value in enumerate(argv):
        if value.startswith(flag + "="):
            found.append(value.split("=", 1)[1])
        elif value == flag and index + 1 < len(argv):
            found.append(argv[index + 1])
    return found


def unique(argv, flag):
    found = values(argv, flag)
    require(len(found) == 1, "Missing or ambiguous required process option: " + flag)
    return found[0]


def verify_worker_options(argv):
    forbidden = {"--workers-path", "--disable-worker-version-check"}
    require(not any(value.split("=", 1)[0] in forbidden for value in argv),
            "Relay worker path or version-check override is present")


def process(proc):
    try:
        before = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        if before[0] == "Z":
            return None
        executable = (proc / "exe").resolve(strict=True)
        argv = [os.fsdecode(v) for v in (proc / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")]
        after = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        if before[19] != after[19] or after[0] == "Z":
            return None
        return {"pid": int(proc.name), "start_ticks": before[19], "executable": str(executable)}, argv
    except (OSError, ValueError, IndexError):
        return None


def verify(run, binary, proc_root=Path("/proc"), pinned=None):
    run, binary = Path(run).resolve(strict=True), Path(binary).resolve(strict=True)
    network = (run / "network").resolve(strict=True)
    require(network.is_relative_to(run) and network != run, "Generated network escapes selected run")
    descriptor = (network / "zombie.json").resolve(strict=True)
    require(descriptor.is_relative_to(network), "Generated descriptor escapes selected run")
    require(descriptor.stat().st_size <= 16 * 1024 * 1024, "Generated descriptor exceeds bound")
    descriptor_bytes = descriptor.read_bytes()
    descriptor_hash = hashlib.sha256(descriptor_bytes).hexdigest()
    generated = json.loads(descriptor_bytes)
    relays = generated["relay"]
    paras = generated["paras"]["1000"]["nodes"]
    require(len(relays) == 2 and len(paras) == 2, "Expected exactly two relay and two parachain definitions")
    if pinned is None:
        spec = importlib.util.spec_from_file_location("pinned_tools", Path(__file__).with_name("setup-tools.py"))
        tools = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tools)
        pinned = {name: tools.TOOLS[name][1] for name in BINARY_NAMES[:3]}
    paths = {name: (binary / name).resolve(strict=True) for name in BINARY_NAMES}
    require(all(path.is_relative_to(binary) and path.is_file() for path in paths.values()),
            "Supplied binary path escapes binary directory or is not a file")
    require(all(paths[name].parent == binary for name in BINARY_NAMES[:3]),
            "Stock relay and workers must share the supplied executable directory")
    hashes = {name: sha256(path) for name, path in paths.items()}
    require(all(hashes[name] == pinned[name] for name in BINARY_NAMES[:3]), "Stock relay/worker hash differs from pinned tools")
    expectations = []
    for role, nodes, ports, executable_name in (
        ("relay", relays, {9945: 30341, 9946: 30342}, "polkadot"),
        ("parachain", paras, {9950: 30343, 9951: 30344}, "parachain-template-node"),
    ):
        seen = set()
        for node in nodes:
            name = node["name"]
            require(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_-]+", name), "Invalid generated node name")
            spec = node["spec"]
            port = spec["rpcPort"]
            require(port in ports and port not in seen and spec["p2pPort"] == ports[port], "Unexpected or duplicate generated ports")
            seen.add(port)
            require(Path(spec["command"]).resolve(strict=True) == paths[executable_name], "Generated node command differs from supplied binary")
            base = (network / name / "data").resolve(strict=True)
            require(base.is_relative_to(network), "Generated base path escapes selected network")
            expectations.append({"name": name, "role": role, "rpc_port": port, "p2p_port": ports[port],
                                 "base_path": str(base), "executable": str(paths[executable_name]),
                                 "binary_sha256": hashes[executable_name]})
    require(len({item["base_path"] for item in expectations}) == 4, "Generated base paths are ambiguous")
    candidates = []
    for proc in proc_root.iterdir():
        if not proc.name.isdecimal():
            continue
        found = process(proc)
        if found is None or found[0]["executable"] not in {str(paths["polkadot"]), str(paths["parachain-template-node"])}:
            continue
        identity, argv = found
        bases = values(primary(argv), "--base-path")
        if not any(Path(base).resolve().is_relative_to(network) for base in bases):
            continue
        require(len(bases) == 1, "Ambiguous base path in selected network process")
        candidates.append((identity, argv, str(Path(bases[0]).resolve(strict=True))))
    require(len(candidates) == 4, "Expected exactly four live node processes in selected network")
    records = []
    for expected in expectations:
        matches = [(identity, argv) for identity, argv, base in candidates
                   if base == expected["base_path"] and identity["executable"] == expected["executable"]]
        require(len(matches) == 1, "Missing or ambiguous live process for " + expected["name"])
        identity, argv = matches[0]
        flags = primary(argv)
        require(unique(flags, "--rpc-port") == str(expected["rpc_port"]), "Live RPC port differs from generated node")
        require(values(flags, "--listen-addr") == [f"/ip4/127.0.0.1/tcp/{expected['p2p_port']}/ws"], "Live P2P address differs from expected loopback listener")
        require(unique(flags, "--database") == ("paritydb" if expected["role"] == "relay" else "nomt"), "Unexpected live database backend")
        entry = {**expected, **identity, "expected_ports_in_arguments": True, "database_argument_verified": True}
        if expected["role"] == "relay":
            verify_worker_options(argv)
            require("--validator" in flags, "Relay process is not a validator")
            require(not any(v.split("=", 1)[0] == "--insecure-validator-i-know-what-i-do" for v in argv), "Relay insecure validator flag is present")
            launch = generated["client"]["processMap"][expected["name"]]
            require(launch["pid"] == identity["pid"], "Relay process differs from generated launcher PID")
            log = Path(launch["logs"]).resolve(strict=True)
            require(log == (network / (expected["name"] + ".log")).resolve(strict=True) and log.is_relative_to(network), "Relay log escapes generated node layout")
            with log.open("rb") as stream:
                content = stream.read(16 * 1024 * 1024 + 1)
            require(len(content) <= 16 * 1024 * 1024, "Relay startup log exceeds inspection bound")
            confirmations = [i for i, line in enumerate(content.decode(errors="replace").splitlines(), 1) if MARKER in line]
            require(bool(confirmations), "Secure Validator Mode startup confirmation is missing")
            entry.update(validator=True, insecure_validator_flag_absent=True,
                         worker_path_and_version_overrides_absent=True,
                         secure_mode={"log": str(log), "line": confirmations[0], "message": MARKER,
                                      "observed_prefix_bytes": len(content), "observed_prefix_sha256": hashlib.sha256(content).hexdigest()})
        else:
            require(("--collator" in flags) == (expected["rpc_port"] == 9950), "Parachain collator/follower roles differ")
        require(process(proc_root / str(identity["pid"])) == (identity, argv), "Node process changed during verification")
        records.append(entry)
    require(hashes == {name: sha256(path) for name, path in paths.items()}, "Supplied binary changed during verification")
    require(sha256(descriptor) == descriptor_hash, "Generated descriptor changed during verification")
    require(all(process(proc_root / str(identity["pid"])) == (identity, argv)
                for identity, argv, _ in candidates), "Node process changed before verification completed")
    return {"passed": True, "run": str(run), "generated_descriptor": str(descriptor),
            "generated_descriptor_sha256": descriptor_hash, "binaries_sha256": hashes,
            "stock_relay_and_workers_verified": True, "live_node_count": 4,
            "secure_relay_validator_count": 2, "nodes": records,
            "scope": "Process identity, generated ports and secure-mode startup evidence; RPC/consensus and worker sandbox probes are separate."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--bin-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="Fresh result JSON file")
    args = parser.parse_args()
    output = args.out.expanduser().resolve()
    require(not output.exists(), "Result file already exists")
    output.parent.mkdir(parents=True, exist_ok=True)
    result = {"passed": False, "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    try:
        result.update(verify(args.run, args.bin_dir))
    except Exception as error:
        result["error"] = type(error).__name__ + ": " + str(error)
        raise
    finally:
        with output.open("x") as stream:
            json.dump(result, stream, indent=2)
            stream.write("\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
