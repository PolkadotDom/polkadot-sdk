#!/usr/bin/env python3
"""Read-only integrity/consistency checks for the public showcase evidence.

This verifies recorded evidence, not live consensus or the truth of a forged,
entirely rewritten bundle. SHA256 here is an integrity check, not a signature.
Use --source-root WORKSPACE to also verify the original source-file hashes.
No network requests, imports from the bundle, or writes are performed.
"""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys


class VerificationError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise VerificationError(message)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON object key")
        result[key] = value
    return result


def decode(data):
    def invalid_constant(_):
        raise VerificationError("Non-finite JSON number")
    return json.loads(data, object_pairs_hook=unique_object, parse_constant=invalid_constant)


def read(path):
    require(path.is_file(), "Evidence is not a regular file")
    require(path.stat().st_size <= 1024 * 1024, "Compact evidence file exceeds 1 MiB")
    return path.read_bytes()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def relative(name):
    require(isinstance(name, str) and name, "Missing relative evidence filename")
    require("\\" not in name and ":" not in name, "Non-portable or absolute evidence link")
    path = PurePosixPath(name)
    require(not path.is_absolute() and all(p not in ("", ".", "..") for p in name.split("/")),
            "Evidence link traverses outside its root")
    return path


def confined(root, name, evidence=False):
    parts = relative(name).parts
    if evidence:
        require(len(parts) >= 2 and parts[0] == "evidence", "Copy link must be under showcase/evidence")
    path = root.joinpath(*parts).resolve(strict=True)
    boundary = (root / "evidence").resolve(strict=True) if evidence else root
    if evidence:
        require(boundary == root / "evidence", "Evidence directory must not redirect through a symlink")
    require(path.is_relative_to(boundary), "Evidence link or symlink escapes its root")
    return path


PRIVATE_KEYS = {
    "argv", "environment", "env", "pid", "processes", "private_key", "secret",
    "mnemonic", "seed", "node_key", "base_path", "rpc", "executable", "stop_command",
    "api_key", "access_token", "password", "authorization",
}
LOCAL_OR_SECRET = re.compile(
    r"(?<![A-Za-z])[A-Za-z]:[\\/]|/(?:mnt|home|tmp|Users)/|"
    r"127\.0\.0\.1|localhost|--node-key|-----BEGIN [A-Z ]*PRIVATE KEY-----|\\\\[A-Za-z]|https?://[^/\s]*@"
)


def public_safe(value):
    if isinstance(value, dict):
        for key, child in value.items():
            require(key.lower().replace("-", "_") not in PRIVATE_KEYS, "Private/process field in public evidence")
            public_safe(key)
            public_safe(child)
    elif isinstance(value, list):
        for child in value:
            public_safe(child)
    elif isinstance(value, str):
        require(not LOCAL_OR_SECRET.search(value), "Local path, endpoint or private material in public evidence")


def hex_hash(value, prefixed=True):
    pattern = r"0x[0-9a-f]{64}" if prefixed else r"[0-9a-f]{64}"
    require(isinstance(value, str) and re.fullmatch(pattern, value), "Invalid 256-bit hash")


PVF_CASES = {
    "omitted present value", "false absence", "forged value", "unsupported proof version",
    "wrong parent state root with valid linkage and Aura seal", "wrong relay storage root",
    "forged post-state root with valid Aura seal", "truncated witness",
}
NETWORK_CHECKS = {
    "collator and follower agree on relay-finalized header", "NOMT nodes agree on genesis",
    "recipient receives exact amount", "follower independently agrees on recipient state",
    "signed nonce committed", "exact finalized transaction replay rejected",
    "different payload with spent nonce rejected", "forged signature rejected",
    "state proof uses NOMT witness", "offline proof authenticates balance against relay-finalized root",
    "offline proof authenticates absent key", "offline verifier rejects forged account value",
    "offline verifier rejects unwitnessed absence", "offline verifier rejects wrong root",
}
RESTART_CHECKS = {
    "existing databases reused", "relay finalized beyond both previous best heads",
    "balances and spent nonce preserved", "previous finalized headers and hashes preserved",
    "independent follower state agreement",
}


def verify(manifest_path, source_root=None):
    manifest_path = Path(manifest_path).resolve(strict=True)
    root = manifest_path.parent
    original_root = Path(source_root).resolve(strict=True) if source_root else None
    manifest = decode(read(manifest_path))
    public_safe(manifest)
    require(manifest["schema_version"] == 1, "Unsupported manifest schema")
    bundled = {}
    originals_checked = 0
    for source in manifest["sources"]:
        name = source["file"]
        require(name not in bundled, "Duplicate bundled source")
        data = read(confined(root, name, evidence=True))
        hex_hash(source["sha256"], False)
        require(digest(data) == source["sha256"], "Bundled SHA256 mismatch")
        value = decode(data) if name.endswith(".json") else data.decode("utf-8")
        public_safe(value)
        bundled[name] = value
        origins = list(source.get("source_files", []))
        if "source_file" in source:
            origins.append({"file": source["source_file"], "sha256": source["source_sha256"]})
        for origin in origins:
            relative(origin["file"])
            hex_hash(origin["sha256"], False)
            if original_root:
                raw = read(confined(original_root, origin["file"]))
                require(digest(raw) == origin["sha256"], "Original source SHA256 mismatch")
                originals_checked += 1
        require(type(source["derived"]) is bool, "Copy provenance must identify derivation")
        if source["derived"]:
            require(bool(source.get("transformation")), "Derived copy lacks transformation description")
        else:
            require(source.get("source_sha256") == source["sha256"], "Unchanged copy differs from source hash")

    def artifact(name):
        relative(name)
        require(name in bundled, "Claim refers to an unverified artifact")
        return bundled[name]

    q = manifest["qualification"]
    require(q["passed"] is True and q["kind"] == "historical completed qualification", "Historical qualification did not pass")
    require(q["network_scope"] == "local development network", "Development scope must remain explicit")
    require(q["tests"]["focused_passed"] == 27 and q["tests"]["failed"] == 0, "Invalid focused test total")
    expected_suites = {"evidence/parachain-state-backend-tests.log": 13,
                       "evidence/parachain-pvf-backend-tests.log": 13,
                       "evidence/parachain-relay-rpc-tests.log": 1}
    require(len(q["tests"]["suites"]) == 3, "Expected three distinct focused suites")
    require({s["source"] for s in q["tests"]["suites"]} == set(expected_suites), "Unexpected test suite sources")
    for suite in q["tests"]["suites"]:
        text = artifact(suite["source"])
        results = re.findall(r"^test result: ok\. (\d+) passed; (\d+) failed; (\d+) ignored;", text, re.M)
        count = expected_suites[suite["source"]]
        require(results == [(str(count), "0", "0")], "Test result does not back claimed count")
        names = re.findall(r"^test (.+) \.\.\. ok$", text, re.M)
        require(len(names) == len(set(names)) == count, "Passing test names are missing or duplicated")
        require((suite["passed"], suite["failed"], suite["ignored"]) == (count, 0, 0), "Suite claim disagrees with log")

    network = artifact("evidence/network-result.json")
    require(q["network"] == network and network["passed"] is True, "Network claim differs from evidence")
    require(len(network["checks"]) == len(NETWORK_CHECKS) and set(network["checks"]) == NETWORK_CHECKS, "Network security checks are incomplete")
    inclusion = network["finalized_inclusion"]
    require(network["transfer_block"] == inclusion["parachain_hash"], "Transfer is not the finalized inclusion")
    require(inclusion["relay_finalized_number"] > 0 and inclusion["parachain_number"] > 0, "Invalid finality heights")
    for value in (network["transaction_hash"], network["transfer_block"], inclusion["relay_finalized_hash"]):
        hex_hash(value)

    pvf = artifact(q["pvf"]["source"])
    require(pvf["passed"] is True, "PVF replay did not pass")
    require(set(pvf["checks"]) == {"actual exported candidate validates", "validated head equals exported head", "canonical reconstruction validates"}, "PVF positive controls are missing")
    require(len(pvf["rejections"]) == 8 and {r["case"] for r in pvf["rejections"]} == PVF_CASES, "Eight distinct PVF mutations required")
    require(all(r["outcome"] == "Wasm execution trap" for r in pvf["rejections"]), "PVF rejection is not a validation trap")
    require(q["pvf"]["malformed_cases_rejected"] == len(q["pvf"]["negative_cases"]) == 8 and set(q["pvf"]["negative_cases"]) == PVF_CASES, "PVF claims disagree")
    require(all(q["pvf"][field] is True for field in ("valid_candidate_accepted", "returned_head_matches", "canonical_reconstruction_accepted")), "PVF positive claim missing")
    require(q["pvf"]["candidate_hash"] == pvf["candidate_hash"] and q["pvf"]["candidate_number"] == pvf["candidate_number"], "PVF candidate mismatch")

    restarts = [artifact("evidence/restart-clean.json"), artifact("evidence/restart-kill.json")]
    require(q["restarts"] == restarts, "Restart summaries differ from evidence")
    require([r["mode"] for r in restarts] == ["clean shutdown", "SIGKILL"], "Both restart modes required")
    for restart in restarts:
        require(restart["passed"] is True and restart["node_count"] == 2, "Both parachain nodes must recover")
        require(restart["account_state_bytes_unchanged"] is True and set(restart["checks"]) == RESTART_CHECKS, "Restart preservation checks incomplete")
        best = restart["pre_restart_best_heights"]
        before, after = restart["before"], restart["after"]
        require(len(best) == 2 and all(type(n) is int and n >= 0 for n in best), "Invalid prior best heights")
        require(restart["minimum_new_height"] == max(best) + 1 and after["parachain_number"] >= restart["minimum_new_height"], "Restart did not finalize beyond both prior best heads")
        require(after["relay_finalized_number"] > before["relay_finalized_number"] and after["parachain_number"] > before["parachain_number"], "Restart finality did not advance")
        require(after["parachain_hash"] != before["parachain_hash"], "Restart reused an old finalized block")
        for point in (before, after):
            for key in ("relay_finalized_hash", "parachain_hash", "state_root"):
                hex_hash(point[key])

    secure = artifact(q["relay"]["source"])
    require(secure["passed"] is True and secure["validator_count"] == 2 and secure["insecure_validator_flag_absent"] is True, "Two secure validators not established")
    logs = secure["secure_mode_log_confirmations"]
    require(len(logs) == 2 and len({v["validator"] for v in logs}) == 2 and all(v["message"] == "Running in Secure Validator Mode." and v["source_line"] > 0 for v in logs), "Secure startup confirmations incomplete")
    require(q["relay"]["secure_validator_mode_count"] == 2 and q["relay"]["source_changes_required"] is False, "Relay claims disagree")
    sandbox = artifact("evidence/sandbox-result.json")
    require(sandbox["all_capabilities_passed"] is True and len(sandbox["checks"]) == 4 and all(c["exit_code"] == 0 for c in sandbox["checks"]), "Sandbox capability checks incomplete")
    require({c["check"] for c in sandbox["checks"]} == {"--check-can-enable-landlock", "--check-can-enable-seccomp", "--check-can-unshare-user-namespace-and-change-root", "--check-can-do-secure-clone"}, "Four distinct sandbox capabilities required")
    require(q["relay"]["worker_sandbox_checks_passed"] == 4, "Sandbox count disagrees")
    cli = artifact("evidence/cli-result.json")
    require(cli["passed"] is True and len(cli["checks"]) == 4 and all(c["exit_code"] == 1 for c in cli["checks"]), "Unsupported CLI configurations were not rejected")
    require({c["case"] for c in cli["checks"]} == {"alternate-database", "warp-sync", "archive-state", "pruned-block-bodies"}, "Four distinct unsupported configurations required")
    require(q["cli_invalid_configurations_rejected"] == 4, "CLI rejection count disagrees")

    hashes = manifest["hashes"]
    for key, expected in (("transaction", network["transaction_hash"]), ("transfer_block", network["transfer_block"]), ("candidate", pvf["candidate_hash"]), ("runtime_wasm_blake2_256", pvf["runtime_wasm_blake2_256"]), ("exported_pov_blake2_256", pvf["exported_pov_blake2_256"]), ("relay_binary_sha256", secure["relay_binary_sha256"])):
        require(hashes[key] == expected, "Headline hash differs from source: " + key)
        hex_hash(hashes[key], not key.endswith("sha256"))
    hex_hash(hashes["runtime_wasm_sha256"], False)
    build = artifact("evidence/build-provenance.json")
    require(build["binaries_sha256"]["polkadot"] == hashes["relay_binary_sha256"], "Relay binary provenance mismatch")
    require(manifest["runtime_limits"] == artifact("evidence/runtime-contract.json")["runtime_limits"], "Runtime scope changed without evidence")
    snapshot = artifact("evidence/live-snapshot.json")
    require(manifest["live_snapshot"] == snapshot and snapshot["not_a_continuous_monitor"] is True, "Live snapshot is mislabeled or inconsistent")
    require(bool(snapshot["observed_at_utc"]) and len(manifest["caveats"]) >= 4, "Snapshot timestamp or scope caveats missing")
    require(manifest["privacy"]["public_safe_projection"] is True and manifest["privacy"]["derived_copies_are_labeled"] is True, "Public projection metadata missing")
    return {"passed": True, "files_verified": len(bundled), "original_sources_verified": originals_checked,
            "focused_tests": 27, "pvf_rejections": 8, "strict_restart_modes": 2, "secure_validators": 2,
            "scope": "Recorded evidence integrity and consistency; not fresh consensus verification."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path(__file__).with_name("evidence.json"))
    parser.add_argument("--source-root", type=Path, help="Optional workspace containing original source files")
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.manifest, args.source_root), indent=2))
    except (VerificationError, OSError, ValueError, KeyError, TypeError, IndexError) as error:
        # Do not echo attacker-controlled values, local paths or private data.
        message = str(error) if isinstance(error, VerificationError) else type(error).__name__
        print("Evidence verification failed: " + message, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
