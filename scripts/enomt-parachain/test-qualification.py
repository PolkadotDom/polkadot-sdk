"""Offline regression tests for the local network qualification orchestrator.

Uses archived real evidence as a fixture; no node binaries or network are used.
Run: python3 -B scripts/enomt-parachain/test-qualification.py -v
"""
import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
SCRIPT = Path(__file__).with_name("qualify-network.py").resolve()
spec = importlib.util.spec_from_file_location("qualify_network", SCRIPT)
qualify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qualify)
ARCHIVE = SCRIPT.parents[2] / "test-evidence/upstream-sync-2026-09-12/network"


class PvfEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.result = qualify.load(ARCHIVE / "pvf-replay.json")
        # Only a schema fixture. The September run predates the trie substitution case.
        self.result["rejections"].append({"case": "trie proof substituted for NOMT witness"})
        self.result["expected_rejections"] = 12
        recorded = qualify.load(ARCHIVE / "pvf-inputs-verified/binding.json")
        # Use the independent archived input-binding record, rather than deriving
        # expected hashes from the PVF output that the validator is checking.
        self.binding = {field: recorded[field] for field in (
            "candidate_hash", "candidate_number", "registered_code_blake2_256",
            "exported_pov_blake2_256")}

    def test_current_schema_matches_independent_binding(self):
        qualify.validate_pvf(self.result, self.binding)

    def test_original_archive_is_insufficient_for_current_qualification(self):
        with self.assertRaisesRegex(ValueError, "twelve distinct"):
            qualify.validate_pvf(qualify.load(ARCHIVE / "pvf-replay.json"), self.binding)

    def test_omitted_rejection_is_rejected(self):
        self.result["rejections"].pop()
        with self.assertRaisesRegex(ValueError, "twelve distinct"):
            qualify.validate_pvf(self.result, self.binding)

    def test_duplicate_rejection_cannot_replace_a_required_case(self):
        self.result["rejections"][0] = copy.deepcopy(self.result["rejections"][1])
        with self.assertRaisesRegex(ValueError, "twelve distinct"):
            qualify.validate_pvf(self.result, self.binding)

    def test_false_pass_flag_is_rejected(self):
        self.result["passed"] = False
        with self.assertRaisesRegex(ValueError, "did not pass"):
            qualify.validate_pvf(self.result, self.binding)

    def test_truthy_non_boolean_pass_flag_is_rejected(self):
        self.result["passed"] = "true"
        with self.assertRaisesRegex(ValueError, "did not pass"):
            qualify.validate_pvf(self.result, self.binding)

    def test_missing_positive_case_is_rejected(self):
        self.result["checks"].pop()
        with self.assertRaisesRegex(ValueError, "three required"):
            qualify.validate_pvf(self.result, self.binding)

    def test_duplicate_positive_case_is_rejected(self):
        self.result["checks"][0] = self.result["checks"][1]
        with self.assertRaisesRegex(ValueError, "three required"):
            qualify.validate_pvf(self.result, self.binding)

    def test_wrong_expected_rejection_count_is_rejected(self):
        self.result["expected_rejections"] = 8
        with self.assertRaisesRegex(ValueError, "twelve distinct"):
            qualify.validate_pvf(self.result, self.binding)

    def test_changed_candidate_wasm_or_pov_binding_is_rejected(self):
        for field in ("candidate_hash", "candidate_number", "runtime_wasm_blake2_256",
                      "exported_pov_blake2_256"):
            with self.subTest(field=field):
                changed = copy.deepcopy(self.result)
                changed[field] = 3 if field == "candidate_number" else "0x" + "00" * 32
                with self.assertRaisesRegex(ValueError, "input binding differs: " + field):
                    qualify.validate_pvf(changed, self.binding)


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.before = qualify.load(ARCHIVE / "build-before.json")

    def test_unchanged_build_with_new_capture_time_is_accepted(self):
        after = copy.deepcopy(self.before)
        after["created_utc"] = "2099-01-01T00:00:00Z"
        qualify.compare_builds(self.before, after)

    def test_changed_provenance_fields_are_rejected(self):
        mutations = {
            "repositories": lambda record: record["repositories"][0].update(commit="0" * 40),
            "binaries_sha256": lambda record: record["binaries_sha256"].update({"enomt-pvf-check": "0" * 64}),
            "cargo_lock_sha256": lambda record: record.update(cargo_lock_sha256="0" * 64),
            "rustc": lambda record: record.update(rustc="different compiler"),
            "platform": lambda record: record.update(platform="different platform"),
        }
        for field, mutate in mutations.items():
            with self.subTest(field=field):
                after = copy.deepcopy(self.before)
                mutate(after)
                with self.assertRaisesRegex(ValueError, "identity changed.*" + field):
                    qualify.compare_builds(self.before, after)

    def test_uncommitted_source_drift_is_rejected_even_when_commit_matches(self):
        after = copy.deepcopy(self.before)
        after["repositories"][0]["changed_files_sha256"]["Cargo.toml"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "repositories"):
            qualify.compare_builds(self.before, after)

    def test_missing_provenance_field_is_rejected(self):
        for field in ("repositories", "binaries_sha256", "cargo_lock_sha256", "rustc", "platform"):
            with self.subTest(field=field):
                after = copy.deepcopy(self.before)
                del after[field]
                with self.assertRaisesRegex(ValueError, field):
                    qualify.compare_builds(self.before, after)


class ReadOnlyPlanTests(unittest.TestCase):
    def test_plan_has_no_filesystem_side_effects(self):
        with tempfile.TemporaryDirectory(prefix="enomt-qualification-plan-") as temporary:
            base = Path(temporary)
            output, binary = base / "fresh-output", base / "uninstalled-bin"
            env = dict(os.environ)
            # These tests inspect the plan independently of the caller's build
            # target. Real execution still enforces output/target separation.
            for name in ("CARGO_TARGET_DIR", "ENOMT_PARA_TARGET_DIR"):
                env.pop(name, None)
            command = [sys.executable, "-B", str(SCRIPT), "--bin-dir", str(binary),
                       "--out", str(output), "--timeout", "30", "--plan"]
            completed = subprocess.run(command, capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(list(base.iterdir()), [], "Plan created an output, binary, or other file")
            plan = json.loads(completed.stdout)
            self.assertEqual(plan["timeout_per_wait_seconds"], 30)
            self.assertEqual(plan["retention"], 256)
            commands = {item["name"]: item["argv"] for item in plan["commands"]}
            self.assertEqual(set(commands), {"tools", "sandbox", "cli", "build-before", "launch",
                "process-before", "network", "pvf-bind", "pvf-replay", "faucet", "community", "restart-clean",
                "restart-kill", "process-after", "build-after", "stop"})
            self.assertIn(str(output.resolve() / "run"), commands["stop"])
            self.assertIn(str(binary.resolve()), commands["stop"])
            self.assertEqual(plan["required_results"]["pvf_rejections"], 12)


if __name__ == "__main__":
    unittest.main()
