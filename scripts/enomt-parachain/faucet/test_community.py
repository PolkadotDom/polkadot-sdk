"""Exercise the disposable-account flow through the real HTTP gateway with local fixtures."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

import community
import faucet

spec = importlib.util.spec_from_file_location("gateway", faucet.HERE.parent / "hosting/gateway.py")
gateway = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gateway)
GENESIS = "0x" + "30" * 32
SENDER = "5" + "A" * 47
DEST = "5" + "B" * 47
WALLET = {"account": SENDER, "recipient": DEST, "genesis": GENESIS}
KEYS = {SENDER: "0x" + "23" * 80, DEST: "0x" + "45" * 80}
# The gateway checks V4 framing. Actual signing and proof verification run in smoke.py.
TX = "0x" + ((121 * 4 + 1).to_bytes(2, "little") + b"\x84" + bytes(120)).hex()
HASH = "0x" + hashlib.blake2b(bytes.fromhex(TX[2:]), digest_size=32).hexdigest()
SIGNER = Path("/mock/eno")
FEE = 12345678


def account(nonce, balance):
    return "0x" + (nonce.to_bytes(16, "little") + balance.to_bytes(16, "little")).hex()


def header(number, parent):
    value = {"parentHash": parent, "stateRoot": "0x" + "25" * 32,
             "extrinsicsRoot": "0x" + "34" * 32, "number": hex(number), "digest": {"logs": []}}
    digest = community.public.binding.block_hash(community.public.binding.header_bytes(value))
    return digest, value


class CommunityTests(unittest.TestCase):
    def serve(self, server):
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def setUp(self):
        self.start, self.before = header(20, GENESIS)
        self.end, self.after = header(21, self.start)
        self.genesis = GENESIS
        self.submitted = []
        self.verified = []
        self.estimate = FEE + 10
        self.credited = community.AMOUNT
        self.url = self.serve(gateway.serve(port=0))

    def forward(self, request, port):
        method = request["method"]
        args = request.get("params", [])
        if method == "author_submitExtrinsic":
            self.submitted.append(args)
            result = HASH
        elif method == "state_getStorage":
            key, at = args
            if at == self.start:
                result = account(0, faucet.UNIT) if key == KEYS[SENDER] else None
            elif key == KEYS[SENDER]:
                result = account(1, faucet.UNIT - community.AMOUNT - FEE)
            else:
                result = account(0, self.credited)
        elif method == "state_getReadProof":
            result = {"at": args[1], "proof": {"Nomt": {"keys": args[0]}}}
        else:
            result = {
                "chain_getBlockHash": self.genesis if args == [0] else self.end,
                "state_getRuntimeVersion": {"specName": "demo", "specVersion": 2,
                                            "transactionVersion": 1},
                "system_health": {"isSyncing": False},
                "chain_getFinalizedHead": self.end if self.submitted else self.start,
                "chain_getHeader": self.after if args == [self.end] else self.before,
                "system_accountNextIndex": 0,
                "payment_queryInfo": {"partialFee": str(self.estimate)},
                "chain_getBlock": {"block": {"header": self.after, "extrinsics": [TX]}},
            }[method]
        return json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}).encode()

    def helper(self, binary, *args):
        if binary.name == "enomt-para-proof":
            root, key, value, path = args
            self.assertEqual(root, self.after["stateRoot"])
            self.assertIn(key, json.loads(Path(path).read_text())["keys"])
            self.verified.append((key, value))
            return "verified"
        if args == ("faucet-version",):
            return "demo 2 1"
        return KEYS[args[1]]

    def transfer(self):
        with mock.patch.object(gateway, "forward", self.forward), \
                mock.patch.object(community.public, "helper", self.helper), \
                mock.patch.object(community, "sign", return_value=TX) as sign:
            result = community.transfer(Path("/mock"), SIGNER, WALLET, self.url, 5)
            sign.assert_called_once_with(SIGNER, Path("/mock/account.seed"), "demo-sign",
                                         GENESIS, 0, 20, self.start, DEST, SENDER)
            return result

    def test_claim_checks_public_config_first(self):
        server = faucet.ThreadingHTTPServer(("127.0.0.1", 0), faucet.Handler)
        server.app = app = mock.Mock()
        app.args.genesis = GENESIS
        app.args.daily_limit = 5
        app.args.public_origin = None
        app.sender = faucet.ALICE
        app.host = f"127.0.0.1:{server.server_port}"
        app.origin = self.serve(server)
        app.claim.return_value = {"status": "submitted", "hash": HASH, "accountKey": KEYS[SENDER]}
        with self.assertRaisesRegex(ValueError, "Wrong faucet"):
            community.claim(app.origin, dict(WALLET, genesis=self.end))
        app.claim.assert_not_called()
        self.assertEqual(community.claim(app.origin, WALLET)["hash"], HASH)
        app.claim.assert_called_once_with(SENDER, "127.0.0.1")

    def test_transfer_through_gateway(self):
        result = self.transfer()
        self.assertEqual(self.submitted, [[TX]])
        self.assertEqual(len(self.verified), 4)
        self.assertIn((KEYS[DEST], "absent"), self.verified)
        self.assertTrue(result["proofVerified"])
        self.assertEqual(result["feeBaseUnits"], str(FEE))
        self.assertEqual(result["freeBaseUnits"], "100000000000")
        self.assertEqual(result["account"], DEST)
        self.assertEqual(result["height"], 21)

    def test_chain_pin(self):
        self.genesis = self.start
        with self.assertRaisesRegex(ValueError, "Wrong parachain"):
            self.transfer()
        self.assertFalse(self.submitted)

    def test_unaffordable_fee_rejected(self):
        self.estimate = faucet.UNIT
        with self.assertRaisesRegex(ValueError, "Unexpected fee"):
            self.transfer()
        self.assertFalse(self.submitted)

    def test_recipient_amount_must_match(self):
        self.credited = community.AMOUNT + 1
        with self.assertRaisesRegex(ValueError, "Unexpected transfer"):
            self.transfer()

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "requires Linux file permissions")
    def test_private_disposable_wallet(self):
        def derive(signer, path, command):
            with faucet.open_seed(path) as seed:
                self.assertRegex(seed.read(), b"^0x[0-9a-f]{64}$")
            return SENDER if path.name == "account.seed" else DEST

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(community, "sign", derive):
            wallet = Path(tmp) / "wallet"
            self.assertEqual(community.new(wallet, SIGNER, GENESIS), WALLET)
            self.assertEqual(community.load_wallet(wallet, SIGNER), WALLET)
            with self.assertRaises(FileExistsError):
                community.new(wallet, SIGNER, GENESIS)
            wallet.chmod(0o755)
            with self.assertRaisesRegex(ValueError, "private directory"):
                community.load_wallet(wallet, SIGNER)


if __name__ == "__main__":
    unittest.main()
