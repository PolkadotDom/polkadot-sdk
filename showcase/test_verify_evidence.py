"""Tampering regressions use disposable copies; original evidence stays untouched."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("verify_evidence", HERE / "verify-evidence.py")
VERIFIER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VERIFIER)


class EvidenceVerificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        shutil.copyfile(HERE / "evidence.json", self.root / "evidence.json")
        shutil.copytree(HERE / "evidence", self.root / "evidence")
        self.manifest = json.loads((self.root / "evidence.json").read_text())

    def write_manifest(self):
        (self.root / "evidence.json").write_text(json.dumps(self.manifest))

    def rehash(self, filename, value):
        path = self.root / filename
        path.write_text(json.dumps(value))
        for source in self.manifest["sources"]:
            if source["file"] == filename:
                source["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
                break
        self.write_manifest()

    def verify(self):
        return VERIFIER.verify(self.root / "evidence.json")

    def test_recorded_bundle_passes(self):
        self.assertEqual(self.verify()["focused_tests"], 27)

    def test_altered_copy_fails_sha256_and_cli_returns_nonzero(self):
        with (self.root / "evidence/network-result.json").open("a") as stream:
            stream.write(" ")
        with self.assertRaisesRegex(VERIFIER.VerificationError, "SHA256"):
            self.verify()
        result = subprocess.run([sys.executable, "-B", str(HERE / "verify-evidence.py"),
                                 "--manifest", str(self.root / "evidence.json")], capture_output=True)
        self.assertEqual(result.returncode, 1)

    def test_headline_count_cannot_exceed_recorded_tests(self):
        self.manifest["qualification"]["tests"]["focused_passed"] = 28
        self.write_manifest()
        with self.assertRaisesRegex(VERIFIER.VerificationError, "test total"):
            self.verify()

    def test_rehashed_restart_still_requires_new_finality(self):
        filename = "evidence/restart-kill.json"
        restart = json.loads((self.root / filename).read_text())
        restart["after"]["parachain_number"] = max(restart["pre_restart_best_heights"])
        self.manifest["qualification"]["restarts"][1] = restart
        self.rehash(filename, restart)
        with self.assertRaisesRegex(VERIFIER.VerificationError, "both prior best"):
            self.verify()

    def test_rehashed_pvf_timeout_is_not_a_valid_rejection(self):
        filename = "evidence/pvf-replay.json"
        pvf = json.loads((self.root / filename).read_text())
        pvf["rejections"][0]["outcome"] = "preparation timeout"
        self.rehash(filename, pvf)
        with self.assertRaisesRegex(VERIFIER.VerificationError, "validation trap"):
            self.verify()

    def test_copy_link_must_stay_under_evidence(self):
        for name in ("../outside.json", "/outside.json", "C:\\outside.json", "other/file.json"):
            with self.subTest(name=name):
                self.manifest["sources"][0]["file"] = name
                self.write_manifest()
                with self.assertRaises(VERIFIER.VerificationError):
                    self.verify()

    def test_symlink_cannot_redirect_evidence_directory(self):
        actual = self.root / "moved-evidence"
        (self.root / "evidence").rename(actual)
        try:
            (self.root / "evidence").symlink_to(actual, target_is_directory=True)
        except OSError:
            self.skipTest("Platform does not permit symlink creation")
        with self.assertRaisesRegex(VERIFIER.VerificationError, "symlink"):
            self.verify()

    def test_private_material_rejected_before_claims(self):
        self.manifest["processes"] = [{"argv": ["private command"]}]
        self.write_manifest()
        with self.assertRaisesRegex(VERIFIER.VerificationError, "Private/process"):
            self.verify()

    def test_duplicate_json_keys_rejected(self):
        path = self.root / "evidence.json"
        path.write_text('{"schema_version":1,' + path.read_text()[1:])
        with self.assertRaisesRegex(VERIFIER.VerificationError, "Duplicate JSON"):
            self.verify()


if __name__ == "__main__":
    unittest.main()
