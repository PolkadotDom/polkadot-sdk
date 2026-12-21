"""Offline orchestration tests. The Rust relay verifier separately tests a real Paseo proof."""
import argparse
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "public", Path(__file__).with_name("verify-public.py"))
public = importlib.util.module_from_spec(spec)
spec.loader.exec_module(public)


def header(height):
    return {"number": hex(height), "stateRoot": "0x" + "12" * 32,
            "parentHash": "0x" + "34" * 32, "extrinsicsRoot": "0x" + "56" * 32,
            "digest": {"logs": ["0x0000"]}}


def block_hash(value):
    return public.binding.block_hash(public.binding.header_bytes(value))


class PublicTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.para, self.relay = header(12), header(400)
        self.block, self.anchor = map(block_hash, [self.para, self.relay])
        self.args = argparse.Namespace(
            rpc="https://rpc.invalid", out=Path(temp.name) / "evidence", offline=None,
            bin_dir=Path("/bin"), relay=None, relay_genesis=public.POLKADOT,
            para_id=2001, genesis="0x" + "ab" * 32, code_hash="0x" + "cd" * 32,
            anchor=self.anchor, account="bob", min_height=12)
        self.genesis = self.args.genesis
        self.relay_hashes = dict.fromkeys(public.RELAYS, self.anchor)
        self.relay_proof = {"at": self.anchor, "proof": ["0x34", "0x1234"]}
        self.para_proof = {"at": self.block, "proof": {"Nomt": {"fixture": True}}}
        self.raw = public.binding.header_bytes(self.para)
        self.account = "0x" + "00" * 16 + (10**12).to_bytes(16, "little").hex() + "00" * 48
        self.rejections = []
        self.accepted = []

    def rpc(self, url, method, *params):
        is_para = url == self.args.rpc
        if method == "chain_getBlockHash":
            if params == (0,):
                return self.genesis if is_para else public.POLKADOT
            return self.block if is_para else self.relay_hashes[url]
        if method == "chain_getFinalizedHead":
            return self.anchor
        if method == "chain_getHeader":
            return self.para if is_para else self.relay
        if method == "state_getReadProof":
            if not is_para:
                self.assertEqual(params, (["head-key", "code-key"], self.anchor))
                return self.relay_proof
            self.assertEqual(params[1], self.block)
            self.assertEqual(params[0][0], "account-key")
            self.assertTrue(public.is_hash(params[0][1]))
            return self.para_proof
        if method == "state_getStorage":
            self.assertEqual(params, ("account-key", self.block))
            return self.account
        self.fail(f"Unexpected RPC method {method}")

    def helper(self, binary, *args, stdin="", reject=False):
        if binary.name == "enomt-para-tx":
            return {"account-key": "account-key", "relay-head-key": "head-key"}[args[0]]
        if binary.name == "enomt-relay-proof":
            if args == ("2001",):
                return "head-key\ncode-key"
            self.assertEqual(args, ("2001", self.relay["stateRoot"], self.args.code_hash))
            self.assertEqual(stdin, "0x34\n0x1234\n")
            return "0x" + (public.binding.compact_encode(len(self.raw)) + self.raw).hex()
        self.assertEqual(binary.name, "enomt-para-proof")
        self.assertEqual(json.loads(Path(args[3]).read_text()), {"fixture": True})
        (self.rejections if reject else self.accepted).append(args[:3])
        return "verified"

    def run_check(self):
        rpc = AssertionError("Offline replay called RPC") if self.args.offline else self.rpc
        with patch.object(public, "rpc", side_effect=rpc), \
                patch.object(public, "helper", side_effect=self.helper):
            return public.verify(self.args)

    def capture(self):
        result = self.run_check()
        self.args.offline, self.args.out = self.args.out, None
        self.args.account, self.args.rpc = None, None
        self.accepted.clear()
        self.rejections.clear()
        return result

    def test_replay_without_network_or_writes(self):
        self.args.anchor = None
        captured = self.capture()
        self.args.anchor = self.anchor
        files = {p: p.read_bytes() for p in self.args.offline.iterdir()}
        replay = self.run_check()
        self.assertEqual(replay, dict(captured, offline=True, anchor_pinned=True))
        self.assertEqual(len(self.accepted), 2)
        self.assertEqual(len(self.rejections), 2)
        self.assertEqual(files, {p: p.read_bytes() for p in self.args.offline.iterdir()})

    def test_replay_requires_anchor_and_refuses_online_options(self):
        self.capture()
        self.args.anchor = None
        with self.assertRaisesRegex(ValueError, "pinned"):
            self.run_check()
        self.args.anchor = self.anchor
        self.args.rpc = "https://rpc.invalid"
        with self.assertRaisesRegex(ValueError, "Offline"):
            self.run_check()

    def test_replay_rejects_incorrect_header_pins(self):
        self.capture()
        self.args.anchor = self.block
        with self.assertRaisesRegex(ValueError, "hash to the requested"):
            self.run_check()
        self.args.anchor = self.anchor
        (self.args.offline / "para-header.json").write_text(json.dumps(self.relay))
        with self.assertRaisesRegex(ValueError, "hash to the requested"):
            self.run_check()

    def test_replay_rejects_changed_reports(self):
        result = self.capture()
        for field, value in (("free_base_units", "1"), ("account_key", "fake"),
                             ("state_root", self.block), ("passed", 1), ("para_id", 1000),
                             ("validation_code_hash", self.anchor), ("genesis", self.block)):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "Recorded result"):
                path = self.args.offline / "result.json"
                path.write_text(json.dumps(dict(result, **{field: value})))
                self.run_check()

    def test_replay_rejects_another_account(self):
        self.capture()
        self.args.account = "alice"
        with self.assertRaisesRegex(ValueError, "Recorded result"):
            self.run_check()

    def test_replay_rejects_malformed_artifacts(self):
        self.capture()
        path = self.args.offline / "relay-proof.txt"
        path.write_text("0x34\nNOT-HEX\n")
        with self.assertRaisesRegex(ValueError, "Invalid relay proof"):
            self.run_check()
        path.write_text("a" * (public.LIMIT + 1))
        with self.assertRaisesRegex(ValueError, "file bound"):
            self.run_check()

    def test_bound_evidence_and_controls(self):
        result = self.run_check()
        self.assertEqual(result, json.loads((self.args.out / "result.json").read_text()))
        self.assertEqual(result["free_base_units"], "1000000000000")
        self.assertEqual(result["relay_hash"], self.anchor)
        self.assertEqual(result["para_hash"], self.block)
        root = self.para["stateRoot"]
        self.assertEqual(self.accepted, [(root, "account-key", self.account),
                                         (root, result["absence_key"], "absent")])
        self.assertNotEqual(self.rejections[0][0], root)
        self.assertEqual(self.rejections[1], (root, "account-key", "0x00"))
        with self.assertRaises(FileExistsError):
            self.run_check()

    def test_relay_disagreement(self):
        self.args.anchor = None
        self.relay_hashes[public.RELAYS[1]] = "0x" + "ab" * 32
        with self.assertRaisesRegex(ValueError, "hashes disagree"):
            self.run_check()

    def test_forged_anchor(self):
        self.args.anchor = "0x" + "00" * 32
        with self.assertRaisesRegex(ValueError, "hash to the requested"):
            self.run_check()

    def test_empty_pin_is_not_an_unpinned_check(self):
        self.args.anchor = ""
        with self.assertRaisesRegex(ValueError, "Invalid finalized relay block pin"):
            self.run_check()

    def test_default_anchor_reports_rpc_trust(self):
        self.args.anchor = None
        result = self.run_check()
        self.assertFalse(result["anchor_pinned"])
        self.assertEqual(result["relay_hash"], self.anchor)

    def test_wrong_relay_genesis(self):
        self.args.relay_genesis = "0x" + "01" * 32
        with self.assertRaisesRegex(ValueError, "Wrong relay genesis"):
            self.run_check()

    def test_stale_relay_proof(self):
        self.relay_proof["at"] = self.block
        with self.assertRaisesRegex(ValueError, "standard relay trie"):
            self.run_check()

    def test_wrong_block_on_parachain_proof(self):
        self.para_proof["at"] = self.anchor
        with self.assertRaisesRegex(ValueError, "block-bound"):
            self.run_check()

    def test_trie_response_for_enomt(self):
        self.para_proof["proof"] = ["0x00"]
        with self.assertRaisesRegex(ValueError, "e-NOMT witness"):
            self.run_check()

    def test_unbound_state_root(self):
        self.para["stateRoot"] = "0x" + "77" * 32
        with self.assertRaisesRegex(ValueError, "hash to the requested"):
            self.run_check()

    def test_registration_without_production(self):
        self.args.min_height = 13
        with self.assertRaisesRegex(ValueError, "below"):
            self.run_check()

    def test_advertised_genesis(self):
        self.args.genesis = "0x" + "90" * 32
        with self.assertRaisesRegex(ValueError, "Wrong parachain genesis"):
            self.run_check()

    def test_relay_duplication(self):
        self.args.relay = [public.RELAYS[0], public.RELAYS[0] + "/another-path"]
        with self.assertRaisesRegex(ValueError, "distinct"):
            self.run_check()

    def test_untrusted_transport(self):
        for url in ("http://rpc.invalid", "https://u:p@rpc.invalid", "https://rpc.invalid/?k=v"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                public.endpoint(url)
        self.assertNotEqual(public.endpoint("http://127.0.0.1:9945"),
                            public.endpoint("http://127.0.0.1:9946"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
