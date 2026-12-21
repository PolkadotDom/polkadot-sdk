"""Run with Python 3. Set ENOMT_PARA_NODE to also export with the built node offline."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).with_name("public-genesis.py")
genesis = runpy.run_path(str(SCRIPT))
ALICE = "5GrwvaEF5zXb26Fz9rcQpDWS57CtERHpNehXCPcNoHGKutQY"
BOB = "5FHneW46xGXgs5mUiveU4sbTyGBzmstUspZC92UhjJM694ty"
# Synthetic AccountId32 and peer fixtures. No associated signing keys.
AURA = "5C62Ck4UrFPiBtoCmeSrgF7x9yv9mn38446dhCpsi2mLHiFT"
SECOND = "5C7LYpP2ZH3tpKbvVvwiVe54AapxErdPBbvkYhe6y9ZBkqWt"
FAUCET = "5C8etthaGJi5SkQeEDSaK32ABBjkhwDeK9ksQCTLEGM3EH14"
BOOT = "/dns/boot.example.org/tcp/30333/p2p/12D3KooWA63MKLSkZ6TPyFWTNo41wJAtTxtSiwpmCE2ecWLHtH1m"


def spec(**overrides):
    patch = {
        "aura": {"authorities": [ALICE]}, "balances": {"balances": [[ALICE, 1], [BOB, 2]]},
        "parachainInfo": {"parachainId": 1000},
    }
    local = {
        "id": "local_testnet", "relay_chain": "rococo-local", "protocolId": "template-local",
        "properties": genesis["PROPERTIES"],
        "genesis": {"runtimeGenesis": {"code": "0x1234", "patch": patch}},
    }
    options = dict(relay="polkadot", para_id=2999, aura=[AURA, SECOND], faucet=FAUCET,
                   bootnodes=[BOOT])
    return genesis["make_spec"](local, **{**options, **overrides})


class PublicGenesis(unittest.TestCase):
    def test_replaces_local_settings(self):
        result = spec()
        self.assertEqual(result["chainType"], "Live")
        self.assertEqual(result["protocolId"], "enomt-polkadot-2999")
        self.assertEqual(result["id"], result["protocolId"])
        self.assertEqual(result["relay_chain"], "polkadot")
        self.assertEqual(result["bootNodes"], [BOOT])
        runtime = result["genesis"]["runtimeGenesis"]
        self.assertEqual(runtime["code"], "0x1234")
        self.assertEqual(runtime["patch"], {
            "aura": {"authorities": [AURA, SECOND]},
            "balances": {"balances": [[FAUCET, 10**18]]},
            "parachainInfo": {"parachainId": 2999},
        })

    def test_rejects_development_duplicate_and_bad_keys(self):
        for options in [
            {"aura": [ALICE]}, {"aura": [BOB]}, {"faucet": BOB},
            {"faucet": AURA}, {"aura": [AURA, AURA]}, {"aura": []}, {"aura": [AURA] * 17},
            {"aura": [AURA[:-1] + "X"]}, {"faucet": "0x" + "01" * 32}, {"faucet": "//Alice"},
        ]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                spec(**options)

    def test_rejects_bad_network(self):
        for options in [
            {"relay": "../polkadot"}, {"para_id": 0}, {"para_id": 2**32}, {"bootnodes": []},
            {"bootnodes": [BOOT, BOOT]}, {"bootnodes": ["/dns/boot.example.org/tcp/30333"]},
            {"bootnodes": [BOOT.replace("dns/boot.example.org", "ip4/127.0.0.1")]},
        ]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                spec(**options)

    def test_manager_unlock_is_explicit_and_polkadot_only(self):
        self.assertNotIn("managerUnlock", spec()["genesis"]["runtimeGenesis"]["patch"])
        patch = spec(manager_unlock=True)["genesis"]["runtimeGenesis"]["patch"]
        self.assertEqual(patch["managerUnlock"], {"enabled": True})
        for relay in ["paseo", "polkadot-local"]:
            with self.subTest(relay=relay), self.assertRaises(ValueError):
                spec(relay=relay, manager_unlock=True)

    @unittest.skipUnless(os.environ.get("ENOMT_PARA_NODE"), "Set ENOMT_PARA_NODE for node export")
    def test_offline_export_and_raw_storage_checks(self):
        self.check_export(unlock=False)

    @unittest.skipUnless(os.environ.get("ENOMT_PARA_NODE"), "Set ENOMT_PARA_NODE for node export")
    def test_offline_manager_unlock(self):
        self.check_export(unlock=True)

    def check_export(self, unlock):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "registration"
            command = [
                sys.executable, SCRIPT, "--node", os.environ["ENOMT_PARA_NODE"],
                "--out", out, "--para-id", "2999",
                "--aura", AURA, "--aura", SECOND, "--faucet", FAUCET, "--bootnode", BOOT,
            ]
            if unlock:
                short = subprocess.run([*command, "--enable-manager-unlock"], capture_output=True)
                self.assertIn(b"unrecognized arguments", short.stderr)
                self.assertFalse(out.exists())
                command.append(genesis["UNLOCK_FLAG"])
            manifest = json.loads(subprocess.check_output(command))
            self.assertEqual(manifest, json.loads((out / "manifest.json").read_bytes()))
            self.assertEqual(manifest["relayChain"], "polkadot")
            self.assertIs(manifest["managerUnlockEnabled"], unlock)
            self.assertEqual(manifest["auraPublicKeys"], ["0x" + "01" * 32, "0x" + "02" * 32])
            self.assertEqual(manifest["faucetPublicKey"], "0x" + "03" * 32)
            for name, digest in manifest["sha256"].items():
                self.assertEqual(digest, hashlib.sha256((out / name).read_bytes()).hexdigest())
            for name, field in [("genesis-head", "genesisHash"),
                                ("validation-code", "validationCodeHash")]:
                data = bytes.fromhex((out / (name + ".hex")).read_text()[2:])
                self.assertEqual(manifest[field], "0x" + hashlib.blake2b(
                    data, digest_size=32).hexdigest())
            plain = json.loads((out / "spec.json").read_bytes())
            raw = json.loads((out / "raw.json").read_bytes())
            top = raw["genesis"]["raw"]["top"]
            flag = genesis["MANAGER_UNLOCK"]
            if unlock:
                self.assertEqual(top.pop(flag), "0x01")
            else:
                self.assertNotIn(flag, top)
                top[flag] = "0x01"
            with self.assertRaises(ValueError):
                genesis["check_raw"](raw, plain)
            if unlock:
                top[flag] = "0x01"
            else:
                del top[flag]
            for key in ["PARA_ID", "AURA", "AURA_EXT", "ISSUANCE", "LAST_UPGRADE"]:
                item = genesis[key]
                value, top[item] = top[item], "0x00"
                with self.subTest(key=key), self.assertRaises(ValueError):
                    genesis["check_raw"](raw, plain)
                top[item] = value
            top[genesis["ACCOUNT"] + "ab" * 48] = "0x00"
            with self.assertRaises(ValueError):
                genesis["check_raw"](raw, plain)
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
