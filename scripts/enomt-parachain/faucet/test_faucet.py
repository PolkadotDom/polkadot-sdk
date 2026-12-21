"""Loopback HTTP tests with a deterministic local RPC and signer double."""
import contextlib
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

import faucet

GENESIS = "0x" + "12" * 32
HEAD = "0x" + "34" * 32
KEY = "0x" + "56" * 80
TX = "0x" + "78" * 120
HASH = "0x" + hashlib.blake2b(bytes.fromhex(TX[2:]), digest_size=32).hexdigest()
FIRST, SECOND, THIRD = ("5" + c * 47 for c in "ABC")
ORIGIN = "https://faucet.example.org"


class FakeFaucet(faucet.Faucet):
    genesis = GENESIS
    chain_type = "Live"
    spec = 2
    nonce = 7
    height = 46
    balance = 200 * faucet.UNIT
    uncertain = False

    def __init__(self, args):
        self.broadcasts = []
        self.signatures = []
        super().__init__(args, None)

    def signer(self, command, *args):
        if command == "faucet-account":
            return THIRD
        if command == "account-key":
            if args == ("5" * 48,):
                raise subprocess.CalledProcessError(1, command)
            return KEY
        if command == "faucet-version":
            return "enomt-parachain-runtime 2 1"
        if command in ("faucet-sign", "dev-sign"):
            self.signatures.append((command, *args))
            return TX
        raise AssertionError(command)

    def rpc(self, method, *args):
        if method == "author_submitExtrinsic":
            self.broadcasts.append(args)
            if self.uncertain:
                raise TimeoutError
            return HASH
        raw = bytes([7]) + bytes(15) + self.balance.to_bytes(16, "little")
        return {
            "chain_getBlockHash": self.genesis,
            "system_chainType": self.chain_type,
            "state_getRuntimeVersion": {
                "specName": "enomt-parachain-runtime", "specVersion": self.spec,
                "transactionVersion": 1,
            },
            "chain_getFinalizedHead": HEAD,
            "chain_getHeader": {"number": hex(self.height if args else 50)},
            "system_health": {"isSyncing": False},
            "state_getStorage": "0x" + raw.hex(),
            "system_accountNextIndex": self.nonce,
        }[method]


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.common = ["--signer", __file__, "--genesis", GENESIS, "--db", str(self.root / "db")]
        self.args = faucet.parse_args(self.common + [
            "--public-origin", ORIGIN, "--seed-file", "unused", "--daily-limit", "2",
        ])
        self.server = faucet.ThreadingHTTPServer(("127.0.0.1", 0), faucet.Handler)
        self.server.app = self.app = FakeFaucet(self.args)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path="/claim", address=FIRST, ip="192.0.2.1", origin=ORIGIN,
                host="faucet.example.org", data=None, method="POST"):
        headers = {"Host": host, "Origin": origin, "Content-Type": "application/json"}
        if ip:
            headers["X-Real-IP"] = ip
        body = json.dumps(data if data is not None else {"address": address})
        with contextlib.closing(http.client.HTTPConnection(*self.server.server_address,
                                                         timeout=3)) as conn:
            conn.request(method, path, body if method == "POST" else None, headers)
            response = conn.getresponse()
            payload = response.read()
            if response.headers.get_content_type() == "application/json":
                payload = json.loads(payload)
            return response.status, payload

    def test_http_transfer_and_persistent_limit(self):
        self.assertEqual(self.request(), (202, {
            "status": "submitted", "hash": HASH, "accountKey": KEY,
        }))
        self.assertEqual(self.app.signatures, [("faucet-sign", GENESIS, 7, 46, HEAD, FIRST, THIRD)])
        self.assertEqual(self.app.broadcasts, [(TX,)])
        self.server.app = restarted = FakeFaucet(self.args)
        self.assertEqual(self.request(ip="192.0.2.2")[0], 429)
        self.assertEqual(self.request(address=SECOND)[0], 429)
        self.assertFalse(restarted.signatures)

    def test_rolling_budget_throttle_and_expiry(self):
        now = time.time()
        self.assertEqual(self.request()[0], 202)
        self.assertEqual(self.request(address=SECOND, ip="192.0.2.2")[0], 429)
        with mock.patch("faucet.time.time", return_value=now + 30):
            self.assertEqual(self.request(address=SECOND, ip="192.0.2.2")[0], 202)
        with mock.patch("faucet.time.time", return_value=now + 60):
            self.assertEqual(self.request(address=faucet.ALICE, ip="192.0.2.3")[0], 429)
        with mock.patch("faucet.time.time", return_value=now + faucet.DAY + 1):
            self.assertEqual(self.request()[0], 202)

    def test_missing_or_spoofed_headers_and_invalid_requests(self):
        for options in ({"ip": None}, {"ip": "127.0.0.1,192.0.2.1"}, {"data": {"amount": "9"}},
                        {"data": {"address": FIRST, "amount": 2}}, {"address": "0x" + "aa" * 32},
                        {"address": "5" * 48}, {"address": THIRD}, {"address": "x" * 513}):
            self.assertEqual(self.request(**options)[0], 400, options)
        self.assertEqual(self.request(origin="https://bad.example")[0], 403)
        self.assertEqual(self.request(host="bad.example")[0], 403)
        self.assertFalse(self.app.signatures)

    def test_only_fixed_assets_and_public_config(self):
        for path in faucet.ASSETS:
            status, body = self.request(path, method="GET")
            self.assertEqual(status, 200)
            self.assertTrue(body)
        status, config = self.request("/config", method="GET")
        self.assertEqual(status, 200)
        self.assertEqual(config, {"genesis": GENESIS, "sender": THIRD, "dailyLimit": 2})
        for path in ("/../db", "/faucet.py", "/etc/enomt/faucet.seed"):
            self.assertEqual(self.request(path, method="GET")[0], 404)

    def test_chain_change_and_pending_nonce_fail_before_signing(self):
        for field, value in (("genesis", HEAD), ("chain_type", "Local"), ("spec", 3),
                             ("height", 1), ("nonce", 8), ("balance", faucet.UNIT)):
            with mock.patch.object(self.app, field, value):
                self.assertEqual(self.request()[0], 503, field)
        self.assertFalse(self.app.signatures)
        self.assertEqual(self.request()[0], 202)

    def test_ambiguous_submission_cannot_be_retried(self):
        self.app.uncertain = True
        status, response = self.request()
        self.assertEqual(status, 503)
        self.assertIn(HASH, response["error"])
        self.assertEqual(self.request()[0], 429)
        self.assertEqual(self.app.broadcasts, [(TX,)])

    def test_development_key_never_used_for_public_chain(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            faucet.parse_args(self.common + ["--public-origin", ORIGIN, "--local-alice"])
        args = faucet.parse_args(self.common + ["--local-alice"])
        with self.assertRaisesRegex(RuntimeError, "development chain"):
            FakeFaucet(args)
        with mock.patch.object(FakeFaucet, "chain_type", "Local"):
            dev = FakeFaucet(args)
            dev.claim(FIRST, "127.0.0.1")
            self.assertEqual(dev.signatures[0][0], "dev-sign")

    def test_ip_normalization(self):
        self.assertEqual(faucet.client_network("::ffff:192.0.2.2"), "192.0.2.2")
        self.assertEqual(faucet.client_network("2001:db8::1"), faucet.client_network("2001:db8::2"))

    def test_signer_receives_seed_via_stdin_only(self):
        self.app.seed = io.BytesIO(b"fixture seed")
        with mock.patch("faucet.subprocess.run") as run:
            run.return_value.stdout = (THIRD + "\n").encode()
            for command in ("faucet-account", "faucet-sign", "account-key"):
                faucet.Faucet.signer(self.app, command, FIRST)
                self.assertEqual(run.call_args.args, ([self.args.signer, command, FIRST],))
                stdin = run.call_args.kwargs["stdin"]
                if command.startswith("faucet-"):
                    self.assertEqual(stdin.read(), b"fixture seed")
                else:
                    self.assertEqual(stdin, subprocess.DEVNULL)

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "requires Linux file permissions")
    def test_rejects_readable_seed_and_symlink(self):
        path = self.root / "seed"
        path.write_bytes(b"0x" + b"ab" * 32)
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            faucet.open_seed(path)
        path.chmod(0o600)
        with faucet.open_seed(path) as seed:
            self.assertEqual(seed.read(), path.read_bytes())
        link = self.root / "link"
        link.symlink_to(path)
        with self.assertRaises(OSError):
            faucet.open_seed(link)


if __name__ == "__main__":
    unittest.main()
