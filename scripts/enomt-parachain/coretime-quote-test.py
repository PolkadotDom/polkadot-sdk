"""Offline tests. Run python3 -B scripts/enomt-parachain/coretime-quote-test.py."""
import importlib.util
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("quote", Path(__file__).with_name("coretime-quote.py"))
quote = importlib.util.module_from_spec(spec)
spec.loader.exec_module(quote)

# Coretime Polkadot finalized block 5,756,809 on 2026-12-21.
# 0xaf082102043e3d10e11053cc130e6148de45293ee01c8761c6d6e280c5f05c8b
SALE = bytes.fromhex(
    "c6d50c028013030000e876481700000000000000000000003d9e0600edb10600"
    "450045000b000180ee74b318000000000000000000000025001e000000")
STATUS = bytes.fromhex("500000000000500a0000f78f0600f78f0600")
PARENT = "ParachainSystem.LastRelayChainBlockNumber"
DATA = {"Broker.SaleInfo": SALE, "Broker.Status": STATUS, PARENT: bytes.fromhex("5bfd0c02")}
CONFIG = struct.pack("<II", 3145728, 20480) + bytes(226)


class Costs(unittest.TestCase):
    def test_real_inventory_and_price(self):
        result = quote.bulk(DATA)
        self.assertEqual(result["sale"], 30)
        self.assertEqual(result["available_now"], 32)
        self.assertEqual(result["one_region_spend_dot"], "909.5267854")
        self.assertEqual(result["floor_at_block"], 34597190)
        self.assertEqual(result["region_start_block"], 34698000)
        self.assertEqual(result["region_end_block_exclusive"], 35101200)

    def test_price_curve_and_rounding(self):
        # Start, both lead-in phases, midpoint, floor and after the lead-in.
        for elapsed, expected in [(0, 100), (1, 55), (2, 10), (3, 5.5), (4, 1), (5, 1)]:
            self.assertEqual(quote.price(100, elapsed, 4), expected * 100)
        self.assertEqual(quote.price(10**9, 1, 1024), 100 * 10**9 - 976562 * 180)
        self.assertEqual(quote.dot(1), "0.0000000001")

    def test_unavailable_sale_has_no_spend_quote(self):
        none_offered = SALE[:32] + struct.pack("<HHHBHI", 0, 0, 80, 0, 0, 30)
        for update in [{PARENT: SALE[:4]}, {"Broker.SaleInfo": none_offered},
                       {"Broker.SaleInfo": SALE[:-6] + struct.pack("<HI", 69, 30)}]:
            result = quote.bulk({**DATA, **update})
            self.assertEqual(result["available_now"], 0)
            self.assertIsNone(result["one_region_spend_dot"])

    def test_bad_layout_and_impossible_inventory(self):
        for invalid in [SALE[:-1], SALE + b"x", SALE[:38] + b"\x02" + SALE[39:],
                        SALE[:-6] + struct.pack("<HI", 70, 30)]:
            with self.assertRaises(ValueError):
                quote.bulk({**DATA, "Broker.SaleInfo": invalid})
        with self.assertRaises(ValueError):
            quote.reserve(CONFIG[:-1])

    def test_registration_reserves_maximum_even_for_short_code(self):
        with tempfile.TemporaryDirectory() as directory:
            head = Path(directory) / "genesis-head.hex"
            code = Path(directory) / "validation-code"
            head.write_text("0x" + "00" * 98 + "\n")
            code.write_bytes(bytes(1024))
            result = quote.reserve(CONFIG, head, code)
            self.assertFalse(result["example_head"])
            self.assertEqual(result["initial_id_reserve_dot"], "100")
            self.assertEqual(result["additional_reserve_dot"], "3145.826")
            self.assertEqual(result["total_reserved_dot"], "3245.826")
            self.assertEqual(result["code_bytes"], 1024)
            with self.assertRaisesRegex(ValueError, "too large"):
                quote.reserve(struct.pack("<I", 256) + CONFIG[4:], head, code)
            head.write_text("0x1234")
            with self.assertRaisesRegex(ValueError, "header"):
                quote.reserve(CONFIG, head)


class Providers(unittest.TestCase):
    def replies(self):
        block = "0x" + "ab" * 32
        identity = [quote.GENESIS[quote.RELAY], block]
        header = [{"number": "0x20cfe06"}]
        state = [block, {"specName": quote.RELAY, "specVersion": quote.VERSION},
                 quote.CODE[quote.RELAY], "0x" + struct.pack("<Q", 1000000).hex(),
                 "0x" + CONFIG.hex()]
        return [identity, header, identity, header, state, state.copy()]

    def read(self, replies):
        with patch.object(quote, "rpc", side_effect=replies) as rpc, \
                patch.object(quote.time, "time", return_value=1000):
            anchor, data = quote.snapshot(quote.RELAY)
            self.assertEqual(data["Configuration.ActiveConfig"], CONFIG)
            for call in rpc.call_args_list[-2:]:
                self.assertEqual(call.args[-1], ("state_getStorage",
                    quote.STORAGE[quote.RELAY]["Configuration.ActiveConfig"], anchor["hash"]))

    def test_matching_finalized_snapshot(self):
        self.read(self.replies())

    def test_refuses_wrong_genesis_hash_version_code_or_storage(self):
        for packet, field, bad in [(0, 0, "other"), (5, 0, "other"),
                                   (5, 1, {"specName": quote.RELAY, "specVersion": 1}),
                                   (5, 2, "changed"), (5, 4, "0x00")]:
            replies = self.replies()
            replies[packet][field] = bad
            with self.assertRaises(ValueError):
                self.read(replies)

    def test_stale_anchor(self):
        replies = self.replies()
        replies[4][3] = replies[5][3] = "0x" + "00" * 8
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.read(replies)


if __name__ == "__main__":
    unittest.main()
