"""Offline policy, loopback forwarding, deployment and startup checks."""
from contextlib import closing, contextmanager
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import gateway
import preflight


HERE = Path(__file__).parent
BLOCK = "0x" + "a8" * 32
KEY = "0x" + "09" * 80
SS58 = "5GrwvaEF5zXb26Fz9rcQpDWS57CtERHpNehXCPcNoHGKutQY"
# A synthetic v4 frame, no actual signature. Only the node can validate a transaction.
FRAME = "0x" + ((150 << 2) | 1).to_bytes(2, "little").hex() + "84" + "00" * 149


def encode(method, params=None):
    return json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                       "params": params or []}).encode()


@contextmanager
def background(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


class MockNode(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.received.append((data, self.headers))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(self.server.response)


def request(port, body, path="/"):
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=2)) as conn:
        conn.request("POST", path, body, {"Content-Type": "application/json",
                                         "X-Real-IP": "198.51.100.1",
                                         "Authorization": "never forward"})
        response = conn.getresponse()
        return response.status, response.read()


class GatewayTests(unittest.TestCase):
    def test_participant_and_verification_calls(self):
        for method, params in (
            ("chain_getHeader", []), ("chain_getHeader", [BLOCK]),
            ("chain_getFinalizedHead", []), ("chain_getBlockHash", [0]),
            ("chain_getBlockHash", [974]), ("chain_getBlock", [BLOCK]),
            ("state_getMetadata", [BLOCK]), ("state_getRuntimeVersion", []),
            ("state_getStorage", [KEY, BLOCK]), ("system_health", []),
            ("state_getReadProof", [[KEY, BLOCK], BLOCK]),
            ("system_accountNextIndex", [SS58]), ("payment_queryInfo", [FRAME, BLOCK]),
            ("author_submitExtrinsic", [FRAME]),
        ):
            self.assertEqual(gateway.parse(encode(method, params))["params"], params)

    def test_invalid_requests_never_reach_node(self):
        cases = [b'{"jsonrpc":"2.0","method":"author_insertKey","method":"system_health","id":1}',
                 b'{"jsonrpc":"2.0","method":"system_health"}',
                 b'{"jsonrpc":"2.0","method":"system_health","id":1,"extra":42}',
                 b"[[]]", b"null", b"\xff"]
        for method, params in (
            ("state_call", ["Core_version", "0x"]), ("author_rotateKeys", []),
            ("chain_subscribeNewHeads", []), ("state_getPairs", []),
            ("state_getReadProof", [[KEY] * 5]), ("state_getReadProof", [[KEY, KEY]]),
            ("state_getReadProof", [["0x" + "00" * 129]]),
            ("state_getStorage", ["0x"]), ("state_getStorage", [KEY, "0x01"]),
            ("chain_getBlockHash", [[1, 2]]), ("chain_getBlockHash", [True]),
            ("system_accountNextIndex", ["//Alice"]),
            ("author_submitExtrinsic", [FRAME.replace("84", "04")]),
            ("author_submitExtrinsic", [FRAME + "00"]),
        ):
            cases.append(encode(method, params))
        with background(gateway.serve(0)) as port, patch.object(gateway, "forward") as forward:
            for raw in cases:
                self.assertEqual(request(port, raw)[0], 400)
            self.assertEqual(request(port, b"A" * 4097)[0], 413)
            self.assertEqual(request(port, encode("system_health"), "/other")[0], 400)
            forward.assert_not_called()

    def test_gateway_uses_only_own_headers_and_limits_submissions(self):
        node = ThreadingHTTPServer(("127.0.0.1", 0), MockNode)
        node.received = []
        node.response = b'{"jsonrpc":"2.0","id":1,"result":"ok"}'
        with background(node) as follower, background(gateway.serve(0, follower)) as port:
            raw = encode("author_submitExtrinsic", [FRAME])
            for _ in range(5):
                self.assertEqual(request(port, raw), (200, node.response))
            self.assertEqual(request(port, raw)[0], 429)
            self.assertEqual(len(node.received), 5)
            first, headers = node.received[0]
            self.assertEqual(first, json.loads(raw))
            self.assertNotIn("Authorization", headers)
            self.assertNotIn("X-Real-IP", headers)
            self.assertEqual(request(port, encode("system_health"))[0], 200)

    def test_follower_errors_and_mismatched_responses(self):
        node = ThreadingHTTPServer(("127.0.0.1", 0), MockNode)
        node.received = []
        with background(node) as follower, background(gateway.serve(0, follower)) as port:
            node.response = b'{"jsonrpc":"2.0","id":2,"result":1}'
            self.assertEqual(request(port, encode("system_health"))[0], 502)
            node.response = b'{"jsonrpc":"2.0","id":1,"error":{"message":"private"}}'
            status, result = request(port, encode("system_health"))
            self.assertEqual(status, 200)
            self.assertNotIn(b"private", result)
            self.assertIn("error", json.loads(result))

    def test_ipv6_prefix_limit_global_limit_and_expiry(self):
        rate = gateway.Submissions()
        with patch.object(gateway.time, "monotonic", return_value=123):
            for i in range(5):
                self.assertTrue(rate.accept(f"2001:db8::{i}"))
            self.assertFalse(rate.accept("2001:db8::a"))
            for i in range(55):
                self.assertTrue(rate.accept(f"198.51.100.{i}"))
            self.assertFalse(rate.accept("203.0.113.1"))
        with patch.object(gateway.time, "monotonic", return_value=183):
            self.assertTrue(rate.accept("2001:db8::a"))

    def test_follower_concurrency_bound(self):
        server = gateway.serve(0)
        with background(server) as port, patch.object(gateway, "forward") as forward:
            for _ in range(4):
                self.assertTrue(server.slots.acquire(blocking=False))
            self.assertEqual(request(port, encode("system_health"))[0], 429)
            forward.assert_not_called()
            server.slots.release()
            forward.return_value = b"{}"
            self.assertEqual(request(port, encode("system_health"))[0], 200)


class DeploymentTests(unittest.TestCase):
    def test_proxy_targets_loopback_and_excludes_nodes(self):
        conf = (HERE / "nginx.conf").read_text()
        targets = [line.strip() for line in conf.splitlines() if "proxy_pass " in line]
        self.assertEqual(targets, ["proxy_pass http://127.0.0.1:8790;",
                                   "proxy_pass http://127.0.0.1:8787;"])
        self.assertEqual(conf.count("proxy_pass_request_headers off;"), 2)
        self.assertEqual(conf.count("proxy_set_header X-Real-IP $remote_addr;"), 2)
        self.assertIn("proxy_set_header Origin $http_origin;", conf)
        for role in ("collator", "follower"):
            unit = (HERE / f"enomt-{role}.service").read_text()
            self.assertEqual("--collator" in unit, role == "collator")
            for flag in ("--database nomt", "--sync full", "--blocks-pruning archive",
                         "--rpc-methods safe", "--state-pruning 256",
                         "--relay-chain-rpc-url ws://127.0.0.1:9945",
                         "--listen-addr /ip4/0.0.0.0/tcp/30333"):
                self.assertIn(flag, unit)
            for forbidden in ("--dev", "--alice", "--rpc-external", "--force-authoring"):
                self.assertNotIn(forbidden, unit)

    def test_wrong_relay_rejected(self):
        with patch.object(preflight, "relay", return_value=BLOCK):
            with self.assertRaisesRegex(ValueError, "wrong relay"):
                preflight.check_relay()

    @unittest.skipUnless(os.name == "posix", "Linux file ownership")
    def test_pinned_spec_and_separate_identities(self):
        chain = "enomt-polkadot-1234"
        with tempfile.TemporaryDirectory() as folder, patch.object(
            preflight.subprocess, "check_output", return_value="PeerA"
        ) as inspect:
            base = Path(folder)
            bundle = dict(id=chain, chainType="Live", relay_chain="polkadot",
                          bootNodes=["/dns4/peer.example.org/tcp/30333/p2p/PeerA"])
            raw = base / "raw.json"
            raw.write_text(json.dumps(bundle))
            (base / "peer").touch(mode=0o600)
            fake_node = base / "fake-node"
            fake_node.write_text("sample")
            manifest = dict(chainId=chain, relayChain="polkadot", paraId=1234,
                            sha256={"raw.json": preflight.sha256(raw)}, auraPublicKeys=[BLOCK],
                            nodeSha256=preflight.sha256(fake_node))
            (base / "manifest.json").write_text(json.dumps(manifest))
            preflight.check_bundle("follower", base, base, fake_node)
            store = base / "chains" / chain / "keystore"
            store.mkdir(parents=True)
            (store / ("61757261" + BLOCK[2:])).touch(mode=0o600)
            with self.assertRaisesRegex(ValueError, "follower must not"):
                preflight.check_bundle("follower", base, base, fake_node)
            inspect.return_value = "PeerB"
            preflight.check_bundle("collator", base, base, fake_node)
            raw.write_text("{}")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                preflight.check_bundle("collator", base, base, fake_node)


if __name__ == "__main__":
    unittest.main()
