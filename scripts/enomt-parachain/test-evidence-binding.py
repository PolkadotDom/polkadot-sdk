"""Offline fixtures for candidate input binding and relay worker option checks.

Synthetic headers/RPC and temporary files only; no live RPC, node launch or Cargo.
Run with python3 -B scripts/enomt-parachain/test-evidence-binding.py.
"""
import importlib.util
from pathlib import Path
import json
import shlex
import tempfile
import unittest
from unittest.mock import patch

import relay_tools


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


binding = load("binding", "bind-pvf-inputs.py")
processes = load("processes", "verify-processes.py")


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="enomt-evidence-fixture-")
        self.addCleanup(self.temp.cleanup)
        self.run = Path(self.temp.name)
        (self.run / "network/1000").mkdir(parents=True)
        (self.run / "povs").mkdir()
        self.output = self.run / "output"
        self.output.mkdir()
        self.keys = {"head": b"heads", "code_hash": b"current", "code_prefix": b"code"}
        self.code = b"\x00asm-synthetic-fixture"
        self.code_hash = binding.unhex(binding.block_hash(self.code))
        (self.run / "network/1000/genesis-wasm").write_text("0x" + self.code.hex())
        def header(number, parent):
            return {"number": hex(number), "parentHash": parent, "stateRoot": "0x" + "11" * 32,
                    "extrinsicsRoot": "0x" + "22" * 32, "digest": {"logs": []}}
        self.parent = header(1, "0x" + "00" * 32)
        self.parent_bytes = binding.header_bytes(self.parent)
        self.parent_hash = binding.block_hash(self.parent_bytes)
        self.candidate = header(2, self.parent_hash)
        self.candidate_bytes = binding.header_bytes(self.candidate)
        self.candidate_hash = binding.block_hash(self.candidate_bytes)
        self.relay = header(14, "0x" + "33" * 32)
        self.relay_hash = binding.block_hash(binding.header_bytes(self.relay))
        self.headers = {self.parent_hash: self.parent, self.candidate_hash: self.candidate,
                        self.relay_hash: self.relay}
        self.pvd = (binding.compact_encode(len(self.parent_bytes)) + self.parent_bytes
                    + (14).to_bytes(4, "little") + binding.unhex(self.relay["stateRoot"])
                    + (10485760).to_bytes(4, "little"))
        self.pov = binding.compact_encode(len(self.candidate_bytes)) + self.candidate_bytes
        self.path = self.run / "povs" / f"{self.candidate_hash}_2.pov"
        self.path.write_bytes(self.pov + self.pvd)
        self.code_reads = 0
        self.changed_parent_code = False
        self.changed_api_code = False

    def rpc(self, port, method, params=None):
        if method == "chain_getFinalizedHead" or method == "chain_getBlockHash":
            return self.relay_hash
        if method == "chain_getHeader":
            return self.headers[params[0]]
        if method == "state_getStorage":
            key = binding.unhex(params[0])
            if key == self.keys["head"]:
                return "0x" + (binding.compact_encode(len(self.candidate_bytes)) + self.candidate_bytes).hex()
            if key == self.keys["code_hash"]:
                self.code_reads += 1
                value = b"\xff" * 32 if self.changed_parent_code and self.code_reads > 2 else self.code_hash
                return "0x" + value.hex()
            if key == self.keys["code_prefix"] + self.code_hash:
                return "0x" + (binding.compact_encode(len(self.code)) + self.code).hex()
        if method == "state_call":
            self.assertEqual(params[1:], ["0xe803000000", self.relay_hash])
            if params[0] == "ParachainHost_persisted_validation_data":
                return "0x01" + self.pvd.hex()
            if params[0] == "ParachainHost_validation_code_hash":
                return "0x01" + (b"\xff" * 32 if self.changed_api_code else self.code_hash).hex()
        self.fail("Unexpected fixture RPC")

    def bind(self):
        with patch.object(binding, "storage_keys", return_value=self.keys), \
                patch.object(binding, "rpc", side_effect=self.rpc), \
                patch.object(binding.subprocess, "check_output", return_value="0x" + self.keys["head"].hex()):
            return binding.bind(self.run, self.run, self.output, 2, 10)

    def test_valid_input_is_copied_exactly(self):
        result = self.bind()
        self.assertTrue(result["passed"])
        self.assertEqual((self.output / result["pov_file"]).read_bytes(), self.pov + self.pvd)
        self.assertEqual((self.output / result["wasm_file"]).read_bytes(), self.code)
        self.assertEqual(result["encoded_pov_bytes"], len(self.pov))

    def test_changed_parent_code_is_rejected(self):
        self.changed_parent_code = True
        with self.assertRaisesRegex(ValueError, "code differed at candidate relay parent"):
            self.bind()

    def test_changed_runtime_api_code_is_rejected(self):
        self.changed_api_code = True
        with self.assertRaisesRegex(ValueError, "Validation code hash differs"):
            self.bind()

    def test_forged_max_pov_size_is_rejected(self):
        self.path.write_bytes(self.pov + self.pvd[:-4] + b"\x00" * 4)
        with self.assertRaisesRegex(ValueError, "full PVD differs"):
            self.bind()

    def test_authenticated_but_insufficient_pov_limit_is_rejected(self):
        self.pvd = self.pvd[:-4] + (len(self.pov) - 1).to_bytes(4, "little")
        self.path.write_bytes(self.pov + self.pvd)
        with self.assertRaisesRegex(ValueError, "Encoded PoV exceeds"):
            self.bind()

    def test_pov_header_mismatch_is_rejected(self):
        tampered = bytearray(self.pov)
        tampered[-1] ^= 1
        self.path.write_bytes(tampered + self.pvd)
        with self.assertRaisesRegex(ValueError, "PoV-contained block header differs"):
            self.bind()


class WorkerOptionTests(unittest.TestCase):
    def test_chain_placeholder_survives_preprocessing(self):
        template = {'chain_spec_command': "export '{{chainName}}'"}
        text = relay_tools.local_network_json(template)
        self.assertNotIn('{{', text)
        self.assertEqual(json.loads(text), template)

    def test_local_relay_only(self):
        plain = dict(chainType='Local', id='rococo_local_testnet', bootNodes=[],
                     genesis={'runtimeGenesis': {}})
        relay_tools.check_local_spec(plain, False)
        relay_tools.check_local_spec(dict(plain, genesis={'raw': {}}), True)
        for delta in (dict(chainType='Live'), dict(id='polkadot'), dict(bootNodes=['peer']),
                      dict(genesis={'raw': {}})):
            with self.assertRaises(ValueError):
                relay_tools.check_local_spec({**plain, **delta}, False)

    def test_stock_workers_must_match_the_relay_release(self):
        current = relay_tools.RELEASES['stable2611']
        legacy = relay_tools.RELEASES['stable2512']
        for release, pins in relay_tools.RELEASES.items():
            self.assertEqual(relay_tools.verify_relay_set(pins), release)
        for name in current:
            for changed in (legacy[name], '0' * 64):
                with self.subTest(name=name, digest=changed), self.assertRaises(ValueError):
                    relay_tools.verify_relay_set({**current, name: changed})

    def test_zombienet_exports_plain_and_raw_specs_for_both_releases(self):
        for release, pins in relay_tools.RELEASES.items():
            with patch.object(relay_tools, 'sha256', return_value=pins['polkadot']):
                command = relay_tools.chain_spec_command(Path('bin'), '{{chainName}}')
            args = ['build-spec'] if release == 'stable2512' else ['export-chain-spec']
            for chain, raw in [('rococo-local', False), ('/tmp/relay.json', True)]:
                shell = shlex.join(command).replace('{{chainName}}', chain)
                expected = [str(Path('bin/polkadot')), *args, '--chain', chain]
                if release == 'stable2512':
                    expected.append('--disable-default-bootnode')
                if raw:
                    shell += ' --raw'
                    expected.append('--raw')
                self.assertEqual(shlex.split(shell), expected)

    def test_stock_default_options(self):
        processes.verify_worker_options(["polkadot", "--validator"])

    def test_worker_and_version_overrides_are_rejected(self):
        for option in (["--workers-path", "/other"], ["--workers-path=/other"],
                       ["--disable-worker-version-check"], ["--disable-worker-version-check=true"]):
            with self.subTest(option=option), self.assertRaises(ValueError):
                processes.verify_worker_options(["polkadot", "--validator"] + option)


if __name__ == "__main__":
    unittest.main(verbosity=2)
