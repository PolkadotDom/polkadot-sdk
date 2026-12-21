"""Qualify and clean up one fresh local e-NOMT parachain network.

Requires built parachain binaries, Linux /proc and the secure-validator sandbox
capabilities. --timeout bounds each readiness/consensus wait, not the whole run.
Outputs and logs must be outside both source repositories and the binary/target
directories. --plan prints the intended commands without writes or execution.
This checks local integration; it does not establish public-mainnet readiness.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parent
SDK = SCRIPTS.parents[1]
PORTS = (9945, 9946, 9950, 9951, 30341, 30342, 30343, 30344)
PVF_CHECKS = {"actual exported candidate validates", "validated head equals exported head",
              "canonical reconstruction validates"}
# Match tools/enomt-pvf-check's is_expected_rejection. A timeout, compilation error
# or trap text inside an unrelated backtrace cannot attest to a rejected mutation.
PVF_TRAP = "Execution aborted due to trap: wasm trap: wasm `unreachable` instruction executed"
PVF_REJECTIONS = {"omitted present value", "false absence", "forged value",
                  "trie proof substituted for NOMT witness",
                  "unsupported proof version", "wrong parent state root with valid linkage and Aura seal",
                  "wrong relay storage root", "forged post-state root with valid Aura seal",
                  "truncated witness", "missing Aura seal", "corrupt Aura signature", "duplicate Aura seal"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load(path):
    with Path(path).open() as source:
        return json.load(source)


def digest(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def validate_pvf(result, binding):
    require(result.get("passed") is True, "PVF replay did not pass")
    require(len(result.get("checks", [])) == 3 and set(result["checks"]) == PVF_CHECKS,
            "PVF positive checks differ from the three required cases")
    rejections = result.get("rejections", [])
    require(result.get("expected_rejections") == len(PVF_REJECTIONS) == len(rejections)
            and {item.get("case") for item in rejections} == PVF_REJECTIONS,
            "PVF replay must reject all twelve distinct mutations")
    for item in rejections:
        error = item.get("error")
        require(isinstance(error, str) and error.startswith(PVF_TRAP),
                "Missing Wasm rejection for " + item["case"])
    require("unexpected_failure" not in result, "Unexpected PVF failure recorded")
    for actual, expected in (("candidate_hash", "candidate_hash"),
                             ("candidate_number", "candidate_number"),
                             ("runtime_wasm_blake2_256", "registered_code_blake2_256"),
                             ("exported_pov_blake2_256", "exported_pov_blake2_256")):
        require(result.get(actual) == binding[expected], "PVF input binding differs: " + actual)


def compare_builds(before, after):
    for field in ("repositories", "binaries_sha256", "cargo_lock_sha256", "rustc", "platform"):
        require(before.get(field) is not None and before[field] == after.get(field),
                "Source/build identity changed during qualification: " + field)


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def wait_ready(process, run, timeout):
    deadline = time.monotonic() + timeout
    last_error = "network descriptor and four RPC endpoints are not ready"
    while time.monotonic() < deadline:
        require(process.poll() is None, "Zombienet exited before network readiness; inspect launcher.log")
        try:
            require((run / "network/zombie.json").is_file(), "Waiting for generated node descriptor")
            for port in PORTS[:4]:
                request = urllib.request.Request(f"http://127.0.0.1:{port}",
                    json.dumps({"jsonrpc": "2.0", "id": 1, "method": "system_health", "params": []}).encode(),
                    {"Content-Type": "application/json"})
                with urllib.request.urlopen(request, timeout=min(2, max(0.1, deadline - time.monotonic()))) as response:
                    result = json.load(response)
                require(isinstance(result.get("result"), dict) and "error" not in result,
                        f"RPC {port} returned no health result")
            return
        except (OSError, ValueError) as error:
            last_error = str(error)
        time.sleep(min(1, max(0, deadline - time.monotonic())))
    raise TimeoutError("Network readiness timed out: " + last_error)


def wait_for_community_head(local, binary, height, timeout):
    """Wait until both validators finalize a relay block covering the second transfer."""
    key = subprocess.check_output([binary / "enomt-para-tx", "relay-head-key"], text=True).strip()

    def anchor():
        heights = []
        for port in (9945, 9946):
            finalized = local.rpc(port, "chain_getFinalizedHead")
            heights.append(int(local.rpc(port, "chain_getHeader", [finalized])["number"], 16))
        block = local.rpc(9945, "chain_getBlockHash", [min(heights)])
        require(block == local.rpc(9946, "chain_getBlockHash", [min(heights)]),
                "Relay validators disagree on the finalized anchor")
        raw = bytes.fromhex(local.rpc(9945, "state_getStorage", [key, block])[2:])
        length, offset = local.compact(raw)
        require(len(raw) == offset + length and length >= 98, "Invalid relay HeadData")
        number, _ = local.compact(raw, offset + 32)
        return block if number >= height else None

    return local.wait_for("both relays finalize the community transfer", anchor, timeout)


def serve_demo(binary, output, seconds, launcher, worker):
    """Offer the checked local network for a bounded, loopback-only trial."""
    evidence = load(output / "community/result.json")
    faucet = module("local_faucet", "faucet/faucet.py")
    options = faucet.parse_args(["--genesis", evidence["genesis"], "--local-alice",
                                 "--db", str(output / "local-claims.sqlite3"),
                                 "--signer", str(binary / "enomt-para-tx")])
    with faucet.ThreadingHTTPServer(("127.0.0.1", options.port), faucet.Handler) as server:
        server.app = faucet.Faucet(options, None)
        server.timeout = 1
        print(f"Local trial ready for {seconds} seconds. Keep development keys and ports private.",
              f"Faucet  {server.app.origin}/", "RPC     http://127.0.0.1:8790/",
              f"Genesis {options.genesis}", f"Proof   {output / 'community/result.json'}",
              "Press Ctrl+C to close the trial and stop this network.", sep="\n", flush=True)
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            require(launcher.poll() is None and worker.is_alive(), "Lost launcher or RPC gateway")
            server.handle_request()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="New evidence/run directory outside source and build trees")
    parser.add_argument("--timeout", type=int, default=1200, help="Seconds for each readiness/consensus wait (default: 1200)")
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--demo-seconds", type=int, default=0,
                        help="After verification keep the local faucet and RPC open for up to one hour")
    args = parser.parse_args()
    if args.timeout < 1:
        parser.error("--timeout must be positive")
    if not 0 <= args.demo_seconds <= 3600:
        parser.error("--demo-seconds must be in 0..3600")
    binary, output = args.bin_dir.expanduser().resolve(), args.out.expanduser().resolve()
    forbidden = [SDK, SDK.parent / "enomt", binary]
    forbidden.extend(Path(os.environ[key]).expanduser().resolve()
                     for key in ("CARGO_TARGET_DIR", "ENOMT_PARA_TARGET_DIR") if os.environ.get(key))
    require(not any(output == root or output.is_relative_to(root) or root.is_relative_to(output)
                    for root in forbidden), "Output overlaps source, binary, or build directory")
    require(not output.exists(), "Output must be fresh; existing results are never reused")
    run = output / "run"
    python = [sys.executable, "-B"]

    def script(name, *arguments):
        return python + [str(SCRIPTS / name), *map(str, arguments)]

    commands = [
        ("tools", script("setup-tools.py", "--bin-dir", binary)),
        ("sandbox", script("verify-sandbox.py", "--bin-dir", binary, "--out", output / "sandbox")),
        ("cli", script("verify-cli.py", "--bin-dir", binary, "--out", output / "cli")),
        ("build-before", script("record-build.py", "--bin-dir", binary, "--out", output / "build-before.json")),
        ("launch", ["bash", str(SCRIPTS / "launch.sh"), "--out", str(run), "--retention", "256"]),
        ("process-before", script("verify-processes.py", "--run", run, "--bin-dir", binary, "--out", output / "process-before.json")),
        ("network", script("verify-network.py", "--bin-dir", binary, "--out", output / "network", "--timeout", args.timeout)),
        ("pvf-bind", script("bind-pvf-inputs.py", "--run", run, "--bin-dir", binary, "--out", output / "pvf-inputs", "--block", 2)),
        ("pvf-replay", [str(binary / "enomt-pvf-check"), str(output / "pvf-inputs/registered-validation.wasm"),
                        str(output / "pvf-inputs/candidate-2.pov"), str(output / "pvf-result.json")]),
        ("faucet", script("faucet/smoke.py", "--signer", binary / "enomt-para-tx",
                          "--rpc-port", 8790, "--community", "--timeout", args.timeout)),
        ("community", script("verify-public.py", "--bin-dir", binary, "--out", output / "community",
                             "--rpc", "http://127.0.0.1:8790", "--para-id", 1000,
                             "--relay", "http://127.0.0.1:9945", "--relay", "http://127.0.0.1:9946")),
        ("restart-clean", script("restart-network.py", "--run", run, "--bin-dir", binary, "--mode", "clean", "--timeout", args.timeout)),
        ("restart-kill", script("restart-network.py", "--run", run, "--bin-dir", binary, "--mode", "kill", "--timeout", args.timeout)),
        ("process-after", script("verify-processes.py", "--run", run, "--bin-dir", binary, "--out", output / "process-after.json")),
        ("build-after", script("record-build.py", "--bin-dir", binary, "--out", output / "build-after.json")),
        ("stop", script("stop-network.py", "--run", run, "--bin-dir", binary, "--timeout", 60)),
    ]
    plan = {"out": str(output), "run": str(run), "bin_dir": str(binary), "retention": 256,
            "timeout_per_wait_seconds": args.timeout, "demo_seconds": args.demo_seconds,
            "environment": {"ENOMT_PARA_BIN_DIR": str(binary)},
            "commands": [{"name": name, "argv": command} for name, command in commands],
            "required_results": {"sandbox_checks": 4, "cli_guards": 4, "network_checks": 14,
                                 "pvf_positive": 3, "pvf_rejections": len(PVF_REJECTIONS),
                                 "live_faucet_and_relay_proofs": True, "restart_modes": ["clean", "kill"]}}
    if args.plan:
        print(json.dumps(plan, indent=2))
        return
    require(sys.platform == "linux" and Path("/proc").is_dir(), "Execute this harness on Linux or Ubuntu WSL")
    require(sys.flags.optimize == 0 and not os.environ.get("PYTHONOPTIMIZE"),
            "Python optimization would disable assertions in existing verification scripts")
    output.mkdir(parents=True, exist_ok=False)
    logs = output / "logs"
    logs.mkdir()
    environment = {**os.environ, "ENOMT_PARA_BIN_DIR": str(binary), "PYTHONDONTWRITEBYTECODE": "1"}
    result = {"passed": False, "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "plan": plan, "steps": [], "checks": [], "cleanup": {"passed": False, "attempted": False}}
    launcher, launcher_log, gateway = None, None, None
    stop = module("qualify_stop", "stop-network.py")

    def save():
        # Written incomplete from the outset, and on every transition; no old success is copied.
        (output / "qualification-result.json").write_text(json.dumps(result, indent=2) + "\n")

    def execute(name, command, timeout=None):
        step = {"name": name, "passed": False, "argv": command, "log": str(logs / (name + ".log"))}
        result["steps"].append(step)
        save()
        print("RUN " + name, flush=True)
        started = time.monotonic()
        try:
            with Path(step["log"]).open("x") as stream:
                completed = subprocess.run(command, cwd=SDK, env=environment, stdin=subprocess.DEVNULL,
                                           stdout=stream, stderr=subprocess.STDOUT,
                                           timeout=timeout or (args.timeout * 8 + 180))
            step["exit_code"] = completed.returncode
            require(completed.returncode == 0, name + " failed; inspect " + step["log"])
            step["passed"] = True
        finally:
            step["seconds"] = round(time.monotonic() - started, 3)
            if Path(step["log"]).is_file():
                step["log_sha256"] = digest(step["log"])
            save()

    def record_check(label):
        result["checks"].append(label)
        save()
        print("PASS " + label, flush=True)

    def interrupt(signum, _frame):
        raise KeyboardInterrupt("Received signal " + str(signum))

    previous_signals = {sig: signal.signal(sig, interrupt) for sig in (signal.SIGINT, signal.SIGTERM)}
    save()
    try:
        # Refuse to start against another network's listeners, rather than testing or stopping it.
        for port in (*PORTS, 8790, *([8787] if args.demo_seconds else [])):
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", port))
        record_check("all fixed loopback ports were free before launch")
        for name, command in commands[:-1]:
            if name == "launch":
                launcher_log = (logs / "launcher.log").open("x")
                launcher = subprocess.Popen(command, cwd=SDK, env=environment,
                    stdin=subprocess.DEVNULL, stdout=launcher_log, stderr=subprocess.STDOUT,
                    start_new_session=True)
                result["launcher_pid"] = launcher.pid
                save()
                wait_ready(launcher, run, args.timeout)
                identity = stop.launcher_identity(launcher.pid, (binary / "zombienet").resolve(strict=True),
                                                 (run / "network.json").resolve(strict=True))
                require(identity is not None, "Launch child is not the exact pinned Zombienet/config process")
                result["launcher_identity"] = identity
                record_check("owned Zombienet launcher and four RPC endpoints are ready")
                continue
            if name == "faucet":
                gateway = module("gateway", "hosting/gateway.py").serve()
                worker = threading.Thread(target=gateway.serve_forever, daemon=True)
                worker.start()
            if name == "community":
                # Verify the funded account independently from the collator's RPC responses.
                faucet = load(logs / "faucet.log")
                recipient = faucet["transfer"]
                binding = load(output / "pvf-inputs/binding.json")
                local = module("local_network", "verify-network.py")
                anchor = wait_for_community_head(local, binary, recipient["height"], args.timeout)
                command = command + [
                    "--account", recipient["account"], "--genesis", faucet["genesis"],
                    "--min-height", str(recipient["height"]), "--anchor", anchor,
                    "--code-hash", binding["registered_code_blake2_256"],
                    "--relay-genesis", local.rpc(9945, "chain_getBlockHash", [0]),
                ]
            execute(name, command)
            if name == "sandbox":
                data = load(output / "sandbox/sandbox-result.json")
                require(data.get("all_capabilities_passed") is True and len(data.get("checks", [])) == 4,
                        "All four sandbox capability probes must pass")
            elif name == "cli":
                data = load(output / "cli/cli-result.json")
                require(data.get("passed") is True and len(data.get("checks", [])) == 4, "All four CLI guards must pass")
            elif name in ("process-before", "process-after"):
                data = load(output / (name + ".json"))
                require(data.get("passed") is True and data.get("live_node_count") == 4
                        and data.get("secure_relay_validator_count") == 2, "Live process/secure-mode checks failed")
            elif name == "network":
                data = load(output / "network/network-result.json")
                require(data.get("passed") is True and len(data.get("checks", [])) == 14, "All fourteen live network checks must pass")
            elif name == "pvf-bind":
                data = load(output / "pvf-inputs/binding.json")
                require(data.get("passed") is True and data.get("candidate_number") == 2, "Finalized candidate input binding failed")
            elif name == "pvf-replay":
                validate_pvf(load(output / "pvf-result.json"), load(output / "pvf-inputs/binding.json"))
            elif name == "faucet":
                data = load(logs / "faucet.log")
                require(all(data.get(k) is True for k in ("passed", "proofVerified", "duplicateRejected"))
                        and data["freeBaseUnits"] == "1000000000000", "Faucet claim or proof failed")
                transfer = data["transfer"]
                require(transfer["proofVerified"] is True and transfer["freeBaseUnits"] == "100000000000"
                        and int(transfer["feeBaseUnits"]) > 0, "Test account transfer or proof failed")
            elif name == "community":
                data = load(output / "community/result.json")
                require(data["passed"] is True and data["wrong_root_and_value_rejected"] is True
                        and data["account"] == recipient["account"]
                        and data["free_base_units"] == recipient["freeBaseUnits"],
                        "Relay-anchored account proof differs from faucet receipt")
            elif name.startswith("restart-"):
                matches = list(run.glob(name + "-*/restart-result.json"))
                require(len(matches) == 1 and load(matches[0]).get("passed") is True,
                        "Expected one passing fresh " + name + " result")
                result[name + "_result"] = str(matches[0])
            elif name == "build-after":
                compare_builds(load(output / "build-before.json"), load(output / "build-after.json"))
                record_check("source revisions, changed files, lockfile, toolchain and binary hashes remained identical")
            record_check(name + " completed and required evidence validated")
        if args.demo_seconds:
            try:
                serve_demo(binary, output, args.demo_seconds, launcher, worker)
            except KeyboardInterrupt:
                print("Stopping local trial.", flush=True)
        result["qualification_checks_passed"] = True
    except BaseException as error:
        result["error"] = type(error).__name__ + ": " + str(error)
        print(result["error"], file=sys.stderr, flush=True)
    finally:
        # Avoid a second terminal signal skipping the bounded scoped cleanup.
        for sig in previous_signals:
            signal.signal(sig, signal.SIG_IGN)
        if gateway is not None:
            gateway.shutdown()
            gateway.server_close()
            worker.join(timeout=5)
        try:
            if launcher is not None:
                result["cleanup"]["attempted"] = True
                save()
                execute(*commands[-1], timeout=240)
                stopped = load(run / "stop-result.json")
                require(stopped.get("passed") is True, "Scoped network shutdown did not pass")
                require(not stop.matching_nodes({str((binary / name).resolve(strict=True))
                            for name in ("polkadot", "parachain-template-node")}, (run / "network").resolve(strict=True)),
                        "Owned network nodes remain after shutdown")
                launcher.wait(timeout=15)
                result["cleanup"].update(passed=True, launcher_exit_code=launcher.returncode,
                                         result_file=str(run / "stop-result.json"))
            else:
                result["cleanup"].update(passed=True, reason="No network launcher was started")
        except BaseException as error:
            result["cleanup"]["error"] = type(error).__name__ + ": " + str(error)
            print("CLEANUP FAILED: " + result["cleanup"]["error"], file=sys.stderr, flush=True)
        finally:
            if launcher_log is not None:
                launcher_log.close()
                result["launcher_log_sha256"] = digest(logs / "launcher.log")
            result["passed"] = bool(result.get("qualification_checks_passed") and result["cleanup"]["passed"]
                                    and "error" not in result)
            result["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            save()
            for sig, handler in previous_signals.items():
                signal.signal(sig, handler)
    print(json.dumps({"passed": result["passed"], "result": str(output / "qualification-result.json"),
                      "cleanup_passed": result["cleanup"]["passed"]}, indent=2))
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
