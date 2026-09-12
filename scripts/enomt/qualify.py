"""Build, test, and qualify fresh standalone nodes after exclusive target handoff.

Use --plan to inspect commands without creating directories or running anything.
Existing output directories are never reused. Run under WSL Ubuntu.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys
import time

from qualification_support import capture_command, sha256


GROUPS = [
    ("state-backend", "sp-state-machine", "substrate/primitives/state-machine/Cargo.toml", "lib", "sp_state_machine", ["state_backend::tests::"], 10),
    ("state-db", "sc-state-db", "substrate/client/state-db/Cargo.toml", "lib", "sc_state_db", [], 48),
    ("client-db", "sc-client-db", "substrate/client/db/Cargo.toml", "lib", "sc_client_db", ["nomt_recovery", "children_write_read_remove", "delete_only_when_negative_rc"], 6),
]


def test_artifacts(log, target, sdk):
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
                if Path(item.get("manifest_path", "")).resolve() != (sdk / manifest).resolve():
                    continue
                artifact_target = item.get("target", {})
                if artifact_target.get("name") != target_name or artifact_target.get("kind") != [kind]:
                    continue
                executable = Path(item["executable"]).resolve(strict=True)
                if not executable.is_relative_to(target) or not executable.is_file():
                    raise ValueError(f"Test executable escapes selected target: {executable}")
                artifact = {"package": package, "manifest_path": str((sdk / manifest).resolve()),
                            "target_name": target_name, "kind": kind, "executable": str(executable),
                            "sha256": sha256(executable)}
                if name in selected and selected[name] != artifact:
                    raise ValueError(f"Ambiguous compiled test artifacts for {name}")
                selected[name] = artifact
    missing = {group[0] for group in GROUPS} - selected.keys()
    if missing:
        raise ValueError(f"Cargo did not report requested unit test artifacts: {sorted(missing)}")
    return selected



def source_identity(repository):
    def git(*args):
        return subprocess.check_output(
            ["git", "--no-optional-locks", "-c", "core.autocrlf=input",
             "-c", "core.safecrlf=false", "-C", str(repository), *args]
        )
    # HEAD includes staged merge changes; an index-only diff would miss them.
    changed = set(git("diff", "--name-only", "-z", "HEAD", "--").decode().split("\0"))
    changed.update(git("ls-files", "-z", "-o", "--exclude-standard").decode().split("\0"))
    changed.discard("")
    files = {}
    for name in sorted(changed):
        path = repository / name
        if path.is_symlink():
            files[name] = {"symlink": os.readlink(path)}
        elif path.is_file():
            files[name] = {"sha256": sha256(path), "mode": path.stat().st_mode & 0o777}
        else:
            files[name] = {"deleted": True}
    merge_head = repository / git("rev-parse", "--git-path", "MERGE_HEAD").decode().strip()
    return {
        "directory": str(repository),
        "commit": git("rev-parse", "HEAD").decode().strip(),
        "branch": git("branch", "--show-current").decode().strip(),
        "index_tree": git("write-tree").decode().strip(),
        "merge_parents": merge_head.read_text().splitlines() if merge_head.exists() else [],
        "changed_files": files,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=os.environ.get("CARGO_TARGET_DIR")
                        or Path.home() / ".cache/enomt-sdk/target")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--smoke-out", type=Path, required=True)
    parser.add_argument("--replay-out", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--plan", action="store_true")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    sdk = Path(__file__).resolve().parents[2]
    database = sdk.parent / "enomt-solo-db"
    target, output, smoke, replay = (
        path.expanduser().resolve() for path in (args.target, args.out, args.smoke_out, args.replay_out)
    )
    compile_command = ["cargo", "test", "--locked", "--no-run", "--lib",
                       "--message-format=json-render-diagnostics"]
    for _, package, *_ in GROUPS:
        compile_command.extend(["-p", package])
    setup_steps = [
        ("prepare", [sys.executable, "scripts/enomt/prepare-wsl.py"], False, 0),
        ("compile-tests", compile_command, True, 0),
    ]
    final_steps = [
        ("build", ["cargo", "build", "--locked", "-p", "solochain-template-node"], False, 0),
        ("smoke", [sys.executable, "scripts/enomt/smoke.py", "--target", str(target),
                   "--out", str(smoke)], False, 0),
        ("replay", [sys.executable, "scripts/enomt/replay.py", "--target", str(target),
                    "--source", str(smoke / "blocks.jsonl"), "--out", str(replay)], False, 0),
    ]
    settings = {
        "CARGO_TARGET_DIR": str(target), "CARGO_BUILD_JOBS": str(args.jobs),
        "CARGO_PROFILE_DEV_DEBUG": "0", "CARGO_PROFILE_TEST_DEBUG": "0",
        "CARGO_INCREMENTAL": "0", "RUST_TEST_THREADS": "2",
        "WASM_BUILD_WORKSPACE_HINT": str(sdk), "CARGO_TERM_COLOR": "never",
    }
    if args.plan:
        print(json.dumps({"cwd": str(sdk), "environment": settings,
                          "steps": [{"name": name, "argv": command,
                                     "SKIP_WASM_BUILD": "1" if skip else "unset"}
                                    for name, command, skip, _ in setup_steps + final_steps],
                          "test_groups": [{"name": g[0], "manifest": g[2], "target_name": g[4], "args": g[5], "minimum_tests": g[6]} for g in GROUPS],
                          "artifact_resolution": "Exact Cargo compiler-artifact manifest/kind/target matching; no glob selection"}, indent=2))
        return
    for directory in (output, smoke, replay):
        if directory.exists():
            raise FileExistsError(f"Qualification needs a fresh output directory: {directory}")
        if any(directory.is_relative_to(root) for root in (sdk, database, target)):
            raise ValueError(f"Evidence must be outside source and build trees: {directory}")
    if len({output, smoke, replay}) != 3:
        raise ValueError("Evidence, smoke, and replay directories must be distinct")
    if any(a.is_relative_to(b) for a in (output, smoke, replay)
           for b in (output, smoke, replay) if a != b):
        raise ValueError("Evidence, smoke, and replay directories must not contain one another")
    for port in (9957, 9958, 30337, 30338):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", port))
    output.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ, **settings)
    record = {"passed": False, "created_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "platform": platform.platform(), "environment": settings, "steps": []}
    sources = None
    binaries = None
    names = ("solochain-template-node", "enomt-solo-tx", "enomt-solo-proof", "enomt-solo-block")
    try:
        def commands():
            yield from setup_steps
            artifacts = test_artifacts(output / "compile-tests.log", target, sdk)
            record["test_artifacts"] = artifacts
            for name, _, _, _, _, filters, minimum in GROUPS:
                yield name, [artifacts[name]["executable"], *filters], True, minimum
            yield from final_steps

        for name, command, skip_wasm, minimum_tests in commands():
            if skip_wasm:
                env["SKIP_WASM_BUILD"] = "1"
            else:
                env.pop("SKIP_WASM_BUILD", None)
            print(f"START {name}: {output / (name + '.log')}", flush=True)
            log = output / f"{name}.log"
            command_cwd = Path(record["test_artifacts"][name]["manifest_path"]).parent if minimum_tests else sdk
            command_env = dict(env, CARGO_MANIFEST_DIR=str(command_cwd)) if minimum_tests else env
            if minimum_tests and sha256(command[0]) != record["test_artifacts"][name]["sha256"]:
                raise AssertionError(f"{name}: compiled test binary changed")
            step = capture_command(name, command, cwd=command_cwd, env=command_env, log=log)
            step["minimum_tests"] = minimum_tests
            if minimum_tests:
                step["binary_sha256"] = record["test_artifacts"][name]["sha256"]
                if sha256(command[0]) != step["binary_sha256"]:
                    record["steps"].append(step)
                    raise AssertionError(f"{name}: test binary changed during execution")
            record["steps"].append(step)
            if step["exit_code"]:
                raise RuntimeError(f"{name} failed with exit {step['exit_code']}; see {log}")
            if minimum_tests:
                passed, failed = step.get("tests_passed", 0), step.get("tests_failed", 0)
                if failed or passed < minimum_tests:
                    raise AssertionError(f"{name}: expected at least {minimum_tests} passing tests, got {passed}")
            if name == "prepare":
                sources = [source_identity(sdk), source_identity(database)]
                record["source_before"] = sources
                record["rustc"] = subprocess.check_output(["rustc", "--version"], text=True).strip()
                record["target_mount"] = subprocess.check_output(
                    ["findmnt", "-T", str(target), "-n", "-o", "TARGET,FSTYPE,OPTIONS"], text=True).strip()
            if name == "build":
                binaries = {name: sha256(target / "debug" / name) for name in names}
                record["binaries_sha256"] = binaries
                if [source_identity(sdk), source_identity(database)] != sources:
                    raise AssertionError("Source identity changed during qualification; do not qualify mixed sources")
            if name in ("smoke", "replay"):
                run = smoke if name == "smoke" else replay
                result_file = run / "result.json"
                evidence = json.loads(result_file.read_text())
                if evidence.get("passed") is not True:
                    raise AssertionError(f"{name} did not mark all checks passed")
                if name == "smoke":
                    for threshold in ("killed_restart_best_before", "clean_restart_best_before"):
                        if evidence["finalized_height"] <= evidence[threshold]:
                            raise AssertionError(f"Restart did not exceed {threshold}")
                step["result_sha256"] = sha256(result_file)
                step["checks"] = evidence["checks"]
            print(f"PASS {name}", flush=True)
        record["source_after"] = [source_identity(sdk), source_identity(database)]
        if record["source_after"] != sources:
            raise AssertionError("Source identity changed after the build")
        if {name: sha256(target / "debug" / name) for name in names} != binaries:
            raise AssertionError("Qualified executable changed during network checks")
        record["passed"] = True
    except BaseException as error:
        record["error"] = f"{type(error).__name__}: {error}"
        raise
    finally:
        for field in ("tests_passed", "tests_failed", "tests_ignored"):
            record[field] = sum(step.get(field, 0) for step in record["steps"])
        with (output / "result.json").open("x") as stream:
            json.dump(record, stream, indent=2)
            stream.write("\n")
        print(f"Qualification evidence: {output / 'result.json'}", flush=True)


if __name__ == "__main__":
    main()
