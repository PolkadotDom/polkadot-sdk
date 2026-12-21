"""Run focused e-NOMT parachain test groups and retain failure evidence.

Run under WSL after exclusive handoff of the Cargo target. --plan prints commands
without preparing the checkout, creating directories, or running Cargo. Tests use
SKIP_WASM_BUILD=1: afterward run build.sh with SKIP_WASM_BUILD unset before installing
or qualifying live binaries. --extended builds the test Wasm and runs the full
state, client database, RPC, relay RPC and codec unit suites. This runner never
installs binaries or starts nodes.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time

sys.dont_write_bytecode = True
SDK = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SDK / "scripts/enomt"))
from qualification_support import capture_command, sha256


GROUPS = [
    ("state-backend", "sp-state-machine", "substrate/primitives/state-machine/Cargo.toml", "lib", "sp_state_machine", ["state_backend::tests::"], 16),
    ("state-db", "sc-state-db", "substrate/client/state-db/Cargo.toml", "lib", "sc_state_db", [], 49),
    ("client-db", "sc-client-db", "substrate/client/db/Cargo.toml", "lib", "sc_client_db", ["nomt_recovery", "children_write_read_remove", "delete_only_when_negative_rc", "trie_state_sync_preserves_uncommitted_genesis"], 8),
    ("pvf-backend", "enomt-pvf-backend-tests", "tools/enomt-pvf-backend-tests/Cargo.toml", "lib", "enomt_pvf_backend_tests", [], 14),
    ("relay-rpc", "cumulus-relay-chain-rpc-interface", "cumulus/client/relay-chain-rpc-interface/Cargo.toml", "lib", "cumulus_relay_chain_rpc_interface", ["rpc_client::stock_relay_read_proof_wire_format_is_preserved", "--exact"], 1),
    ("relay-proof-merge", "cumulus-client-parachain-inherent", "cumulus/client/parachain-inherent/Cargo.toml", "lib", "cumulus_client_parachain_inherent", ["relay_proof_tests::"], 2),
    ("pvf-check", "enomt-pvf-check", "tools/enomt-pvf-check/Cargo.toml", "bin", "enomt-pvf-check", [], 3),
    ("proof-codec", "cumulus-primitives-core", "cumulus/primitives/core/Cargo.toml", "lib", "cumulus_primitives_core", ["parachain_block_data::tests::"], 5),
    ("rpc-proof", "sc-rpc", "substrate/client/rpc/Cargo.toml", "lib", "sc_rpc", ["read_proof_wire_formats_and_nomt_response_limit"], 1),
    ("demo-runtime", "parachain-template-runtime", "templates/parachain/runtime/Cargo.toml", "lib", "parachain_template_runtime", [], 5),
    ("collator-cli", "parachain-template-node", "templates/parachain/node/Cargo.toml", "bin", "parachain-template-node", ["cli::tests::"], 3),
    ("faucet-signer", "parachain-template-node", "templates/parachain/node/Cargo.toml", "bin", "enomt-para-tx", [], 2),
    ("relay-trie", "enomt-proof-tools", "tools/enomt-proof-tools/Cargo.toml", "bin", "enomt-relay-proof", [], 3),
    ("relay-registrar", "polkadot-runtime-common", "polkadot/runtime/common/Cargo.toml", "lib", "polkadot_runtime_common", ["paras_registrar::tests::para_lock_works", "paras_registrar::tests::deregister_works"], 2),
]


EXTENDED_MINIMUM = {"state-backend": 197, "client-db": 149, "rpc-proof": 74,
                    "relay-rpc": 11, "proof-codec": 23}


def test_artifacts(log, target):
    """Select only exact requested unit targets from Cargo's retained JSON stream."""
    selected = {}
    with Path(log).open(errors="replace") as stream:
        for line in stream:
            try:
                item = json.loads(line)
            except ValueError:
                continue  # json-render-diagnostics also emits human-readable diagnostics.
            if not isinstance(item, dict) or item.get("reason") != "compiler-artifact":
                continue
            if item.get("profile", {}).get("test") is not True or not item.get("executable"):
                continue
            for name, package, manifest, kind, target_name, _, _ in GROUPS:
                if Path(item.get("manifest_path", "")).resolve() != (SDK / manifest).resolve():
                    continue
                artifact_target = item.get("target", {})
                if artifact_target.get("name") != target_name or artifact_target.get("kind") != [kind]:
                    continue
                executable = Path(item["executable"]).resolve(strict=True)
                if not executable.is_relative_to(target) or not executable.is_file():
                    raise ValueError(f"Test executable escapes selected target: {executable}")
                artifact = {"package": package, "manifest_path": str((SDK / manifest).resolve()),
                            "target_name": target_name, "kind": kind, "executable": str(executable),
                            "sha256": sha256(executable)}
                if name in selected and selected[name] != artifact:
                    raise ValueError(f"Ambiguous compiled test artifacts for {name}")
                selected[name] = artifact
    missing = {group[0] for group in GROUPS} - selected.keys()
    if missing:
        raise ValueError(f"Cargo did not report requested unit test artifacts: {sorted(missing)}")
    return selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path,
                        default=os.environ.get("ENOMT_PARA_TARGET_DIR")
                        or os.environ.get("CARGO_TARGET_DIR")
                        or Path.home() / ".cache/enomt-sdk/target")
    parser.add_argument("--out", type=Path, required=True,
                        help="Fresh evidence directory outside SDK, database, and target trees")
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--plan", action="store_true")
    parser.add_argument("--extended", action="store_true",
                        help="Include full state, client DB and RPC suites with test Wasm")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    target = args.target.expanduser().resolve()
    output = args.out.expanduser().resolve()
    database = (SDK.parent / "enomt").resolve()
    compile_command = ["cargo", "test", "--locked", "--no-run", "--lib", "--bins",
                       "--message-format=json-render-diagnostics"]
    for package in dict.fromkeys(group[1] for group in GROUPS):
        compile_command.extend(["-p", package])
    setup_steps = [("prepare", [sys.executable, "scripts/enomt/prepare-wsl.py"], 0),
                   ("compile", compile_command, 0)]
    groups = [
        (*group[:5], [], EXTENDED_MINIMUM[group[0]])
        if args.extended and group[0] in EXTENDED_MINIMUM else group
        for group in GROUPS
    ]
    settings = {
        "CARGO_TARGET_DIR": str(target), "CARGO_BUILD_JOBS": str(args.jobs),
        "CARGO_PROFILE_DEV_DEBUG": "0", "CARGO_PROFILE_TEST_DEBUG": "0",
        "CARGO_INCREMENTAL": "0", "RUST_TEST_THREADS": "2",
        "WASM_BUILD_WORKSPACE_HINT": str(SDK), "CARGO_TERM_COLOR": "never",
    }
    if not args.extended:
        settings["SKIP_WASM_BUILD"] = "1"
    required_next_step = (
        "Run scripts/enomt-parachain/build.sh with SKIP_WASM_BUILD unset and the same native "
        "target before installation or live qualification; focused tests do not validate a fresh runtime Wasm."
    )
    if args.plan:
        print(json.dumps({"cwd": str(SDK), "out": str(output), "environment": settings,
                          "steps": [{"name": name, "argv": command, "minimum_tests": minimum}
                                    for name, command, minimum in setup_steps],
                          "test_groups": [{"name": name, "package": package, "manifest_path": str(SDK / manifest),
                                           "target_name": target_name, "kind": kind, "test_args": filters,
                                           "minimum_tests": minimum}
                                          for name, package, manifest, kind, target_name, filters, minimum in groups],
                          "artifact_resolution": "Resolve exact Cargo compiler-artifact unit executables after the single compile step; no directory globbing.",
                          "required_next_step": required_next_step}, indent=2))
        return
    if output.exists():
        raise FileExistsError(f"Focused tests require a fresh output directory: {output}")
    for tree in (SDK, database, target):
        if output.is_relative_to(tree) or tree.is_relative_to(output):
            raise ValueError(f"Evidence must be separate from source and target trees: {output}")
    output.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ, **settings)
    if args.extended:
        env.pop("SKIP_WASM_BUILD", None)
    record = {"passed": False, "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "platform": platform.platform(), "environment": settings, "steps": [],
              "required_next_step": required_next_step,
              "extended": args.extended,
              "scope": "Unit tests only. Final build provenance and live qualification are separate."}
    try:
        def commands():
            yield from setup_steps
            artifacts = test_artifacts(output / "compile.log", target)
            record["test_artifacts"] = artifacts
            for name, _, _, _, _, filters, minimum in groups:
                yield name, [artifacts[name]["executable"], *filters], minimum

        for name, command, minimum in commands():
            log = output / f"{name}.log"
            print(f"START {name}: {log}", flush=True)
            command_cwd = Path(record["test_artifacts"][name]["manifest_path"]).parent if minimum else SDK
            command_env = dict(env, CARGO_MANIFEST_DIR=str(command_cwd)) if minimum else env
            if minimum and sha256(command[0]) != record["test_artifacts"][name]["sha256"]:
                raise AssertionError(f"{name}: test executable changed before execution")
            try:
                step = capture_command(name, command, cwd=command_cwd, env=command_env, log=log)
            except BaseException as error:
                # Also retain attempts that failed before a child exit status was available.
                step = {"name": name, "argv": command, "cwd": str(command_cwd), "exit_code": None,
                        "log": str(log), "SKIP_WASM_BUILD": env.get("SKIP_WASM_BUILD"),
                        "error": f"{type(error).__name__}: {error}"}
                if log.is_file():
                    step["log_sha256"] = sha256(log)
                record["steps"].append(step)
                raise
            step["minimum_tests"] = minimum
            if minimum:
                step["binary_sha256"] = record["test_artifacts"][name]["sha256"]
                if sha256(command[0]) != step["binary_sha256"]:
                    record["steps"].append(step)
                    raise AssertionError(f"{name}: test executable changed during the run")
            record["steps"].append(step)
            if step["exit_code"]:
                raise RuntimeError(f"{name} failed with exit {step['exit_code']}; see {log}")
            if minimum:
                passed, failed = step.get("tests_passed", 0), step.get("tests_failed", 0)
                if failed or passed < minimum:
                    raise AssertionError(
                        f"{name}: expected at least {minimum} passing tests and no failures; got {passed} passed, {failed} failed"
                    )
            if name == "prepare":
                # Preparation can repair Windows symlinks/newlines. Identify the checkout afterward.
                record["sdk_head_after_preparation"] = subprocess.check_output(
                    ["git", "--no-optional-locks", "-C", str(SDK), "rev-parse", "HEAD"], text=True).strip()
                record["source_identity_scope"] = "HEAD only; working-tree provenance belongs to the final build record."
                record["rustc"] = subprocess.check_output(["rustc", "--version"], text=True).strip()
                record["target_mount"] = subprocess.check_output(
                    ["findmnt", "-T", str(target), "-n", "-o", "TARGET,FSTYPE,OPTIONS"], text=True).strip()
            print(f"PASS {name}" + (f": {step['tests_passed']} tests" if minimum else ""), flush=True)
        record["passed"] = True
    except BaseException as error:
        record["error"] = f"{type(error).__name__}: {error}"
        raise
    finally:
        for field in ("tests_passed", "tests_failed", "tests_ignored"):
            record[field] = sum(step.get(field, 0) for step in record["steps"])
        record["completed_test_groups"] = sum(
            step.get("minimum_tests", 0) > 0 and step.get("exit_code") == 0
            and step.get("tests_failed", 0) == 0
            and step.get("tests_passed", 0) >= step["minimum_tests"] for step in record["steps"]
        )
        with (output / "result.json").open("x") as stream:
            json.dump(record, stream, indent=2)
            stream.write("\n")
        print(f"Focused test evidence: {output / 'result.json'}", flush=True)


if __name__ == "__main__":
    main()
