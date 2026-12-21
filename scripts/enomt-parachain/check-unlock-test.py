"""Offline checks with Polkadot runtime 2007002 examples and synthetic demo state."""
import argparse
import importlib.util
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("unlock", Path(__file__).with_name("check-unlock.py"))
unlock = importlib.util.module_from_spec(spec)
spec.loader.exec_module(unlock)

# Read-only DryRunApi simulation at finalized Polkadot #34405909. The account is a
# public reference fixture only. No signature or balance transfer is involved.
ID = 2034
PARA = ID.to_bytes(4, "little")
LOCATION = bytes.fromhex("05000100c91f")
ACCOUNT = b"para" + PARA + bytes(24)
XCM = bytes.fromhex(
    "051800040000000284d717130000000284d71700060000184604f2070000140d010204000100c91f2000")
COMPLETE = bytes.fromhex(
    "000082ab3a5849700c050870617261f2070000000000000000000000000000000000000000000000000000"
    "00e1f505000000000000000000000000050770617261f207000000000000000000000000000000000000"
    "000000000000000005e43504000000000000000000000000050dfbfcbf0100000000000000000000000000")
WEIGHT = bytes.fromhex("0082ab3a584970")
FEE = b"\0" + (29_359_355).to_bytes(16, "little")
INCOMPLETE = bytes.fromhex("000182ab3a5849700516")
OWNER = bytes([42] * 32)
MANAGER = unlock.ss58(OWNER)
GENESIS = bytes(98)
CODE = bytes([7] * 32)
BUNDLE = {"validationCodeHash": unlock.hexstr(CODE),
          "genesisHash": unlock.scale.block_hash(GENESIS)}


def fixture(stage):
    head = GENESIS if stage == "preflight" else bytes(32) + b"\x08" + bytes(65)
    lock = b"\x01\0" if stage == "confirmed" else b"\0"
    return {
        "timestamp": int(time.time() * 1000).to_bytes(8, "little"),
        "account": bytes(16) + (unlock.ED + unlock.CAP).to_bytes(16, "little") + bytes(48),
        "registration": OWNER + unlock.ED.to_bytes(16, "little") + lock,
        "lifecycle": b"\x01",
        "code": CODE,
        "head": unlock.scale.compact_encode(len(head)) + head,
    }


class UnlockCheck(unittest.TestCase):
    def test_runtime_reference_vector(self):
        self.assertEqual(unlock.unlock_message(ID), (LOCATION, XCM))
        for wrong in (-1, 0, 1000, 1 << 32):
            with self.assertRaises(ValueError):
                unlock.unlock_message(wrong)

    def test_replay_and_controls(self):
        def replay(*responses):
            it = iter(responses)
            return unlock.simulate(lambda *_: next(it), PARA, ACCOUNT, LOCATION, XCM)
        self.assertEqual(replay(WEIGHT, FEE, COMPLETE, INCOMPLETE)["fee_plancks"], 29_359_355)
        # Polkadot #34405941 credited its author instead of dropping the fee credit.
        author = bytes.fromhex("03bcad4ae89b033d823dd32ad149177e99e47f1c1edbfe9e5281f585bc406558")
        credited = COMPLETE[:-19] + b"\x05\x07" + author + COMPLETE[-17:]
        self.assertEqual(replay(WEIGHT, FEE, credited, INCOMPLETE)["fee_plancks"], 29_359_355)
        for replies in [
            [WEIGHT, FEE, COMPLETE, COMPLETE],
            [WEIGHT, FEE, INCOMPLETE],
            [WEIGHT, FEE, COMPLETE[:-1]],
            [WEIGHT, FEE, COMPLETE + b"\0"],
            [WEIGHT, FEE, COMPLETE.replace(ACCOUNT, bytes(32))],
            [WEIGHT, FEE, credited.replace(author, ACCOUNT)],
            [WEIGHT, FEE, credited[:-17] + bytes(17)],
            [WEIGHT, b"\0" + unlock.CAP.to_bytes(16, "little")],
            [WEIGHT, bytes(17)],
            [WEIGHT + b"\0"],
        ]:
            with self.subTest(replies=replies), self.assertRaises(ValueError):
                replay(*replies)

    def test_planning_requires_the_actual_reserving_manager(self):
        state = fixture("preflight")
        with self.assertRaises(ValueError):
            unlock.check_registration(state, "plan", MANAGER, None)
        state.update(head=None, lifecycle=None, code=None)
        unlock.check_registration(state, "plan", MANAGER, None)
        with self.assertRaises(ValueError):
            unlock.check_registration(state, "plan", unlock.ss58(bytes(32)), None)

    def test_preflight_rejects_wrong_genesis_and_lifecycle(self):
        state = fixture("preflight")
        unlock.check_registration(state, "preflight", MANAGER, BUNDLE)
        for changes in [
            {"head": fixture("confirmed")["head"]}, {"code": bytes(32)},
            {"lifecycle": None}, {"lifecycle": b"\x02"}, {"registration": None},
            {"registration": state["registration"][:-1] + b"\x01\x01"},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                unlock.check_registration({**state, **changes}, "preflight", MANAGER, BUNDLE)

    def test_confirmation_requires_explicit_false_after_block_two(self):
        state = fixture("confirmed")
        unlock.check_registration(state, "confirmed", MANAGER, BUNDLE)
        for lock in [b"\0", b"\x01", b"\x01\x01", b"\x01\x02"]:
            modified = dict(state, registration=state["registration"][:-2] + lock)
            with self.subTest(lock=lock), self.assertRaises(ValueError):
                unlock.check_registration(modified, "confirmed", MANAGER, BUNDLE)
        with self.assertRaises(ValueError):
            unlock.check_registration(dict(state, head=fixture("preflight")["head"]),
                                      "confirmed", MANAGER, BUNDLE)

    def test_manifest_must_bind_unlock_and_para(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "manifest.json"
            for relay, pid, flag in [("paseo", ID, True), ("polkadot", ID + 1, True),
                                     ("polkadot", ID, False), ("polkadot", ID, "true")]:
                path.write_text(json.dumps({"relayChain": relay, "paraId": pid,
                                            "managerUnlockEnabled": flag}))
                with self.assertRaises(ValueError):
                    unlock.read_bundle(path, ID)

    def inspect(self, stage, code=unlock.CODE, version=unlock.SPEC, balance=None,
                dry_call="0x00000000044601f20700000000", disagree=False, stale=False):
        args = argparse.Namespace(stage=stage, manager=MANAGER, para_id=ID, relay=["a", "b"],
                                  manifest="manifest.json")
        state = fixture(stage)
        if balance is not None:
            state["account"] = bytes(16) + balance.to_bytes(16, "little") + bytes(48)
        if stale:
            state["timestamp"] = bytes(8)

        def rpc(url, method, *params):
            self.assertEqual(params[-1], "anchor")
            if method == "state_getRuntimeVersion":
                return {"specName": "polkadot", "specVersion": version}
            if method == "state_getStorageHash":
                return "0x00" if disagree and url == "b" else code
            if method == "state_queryStorageAt":
                rows = [[k, unlock.hexstr(v)] for k, v in state.items()]
                return [{"block": "anchor", "changes": rows}]
            self.assertEqual(method, "state_call")
            name, data = params[:2]
            if name == "LocationToAccountApi_convert_location":
                self.assertEqual(data, unlock.hexstr(LOCATION))
                return unlock.hexstr(b"\0" + ACCOUNT)
            if name == "DryRunApi_dry_run_call":
                self.assertEqual(data, "0x0001" + OWNER.hex() + "4602f207000005000000")
                return dry_call
            if name == "XcmPaymentApi_query_xcm_weight":
                return unlock.hexstr(WEIGHT)
            if name == "XcmPaymentApi_query_weight_to_asset_fee":
                return unlock.hexstr(FEE)
            self.assertEqual(name, "DryRunApi_dry_run_xcm")
            if data == unlock.hexstr(LOCATION + XCM):
                return unlock.hexstr(COMPLETE)
            expected = XCM.replace(b"\x46\x04" + PARA, b"\x46\x04" + bytes(4))
            self.assertEqual(data, unlock.hexstr(LOCATION + expected))
            return unlock.hexstr(INCOMPLETE)

        anchor = ("anchor", {"number": "0x5"})
        with patch.object(unlock.public, "relay_anchor", return_value=anchor), \
             patch.object(unlock, "read_bundle", return_value=BUNDLE), \
             patch.object(unlock, "storage_keys", return_value={k: k for k in state}), \
             patch.object(unlock.public, "rpc", side_effect=rpc):
            return unlock.inspect(args)

    def test_full_simulated_preflight_and_post_launch(self):
        self.assertFalse(self.inspect("preflight")["confirmed_unlocked"])
        self.assertTrue(self.inspect("confirmed")["confirmed_unlocked"])
        with self.assertRaises(ValueError):
            self.inspect("confirmed", dry_call="0x0001000003460a000000000000")

    def test_fail_closed_on_change_disagreement_or_insufficient_funds(self):
        for options in [{"code": "0x00"}, {"version": unlock.SPEC + 1}, {"disagree": True},
                        {"balance": unlock.ED + unlock.CAP - 1}, {"stale": True}]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.inspect("preflight", **options)


if __name__ == "__main__":
    unittest.main()
