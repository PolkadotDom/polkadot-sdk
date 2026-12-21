"""Exercise the real nginx request forwarding rules with two fake loopback upstreams.

Only the test copy changes listeners and paths and removes TLS. No certificates,
chain data, keys or external DNS needed. Run after installing nginx as a normal user.
"""
from contextlib import contextmanager
import http.client
import json
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
import unittest

from test_hosting import background, MockNode, encode, HERE


@contextmanager
def nginx(path, rpc, faucet):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proxy = (HERE / "nginx.conf").read_text()
    proxy = proxy.replace("listen 443 ssl;", f"listen 127.0.0.1:{port};")
    proxy = proxy.replace(":8790;", f":{rpc};").replace(":8787;", f":{faucet};")
    with tempfile.TemporaryDirectory() as work:
        initial = [
            "daemon off;", "master_process off;", "pid nginx.pid;", "error_log stderr;",
            "events {}", "http {", "access_log off;", "client_body_temp_path body;",
            "proxy_temp_path proxy;", "fastcgi_temp_path fast;", "uwsgi_temp_path uwsgi;",
            "scgi_temp_path scgi;",
        ]
        conf = Path(work) / "test.conf"
        rules = [line for line in proxy.splitlines() if not line.strip().startswith("ssl_")]
        conf.write_text("\n".join(initial + rules + ["}"]))
        proc = subprocess.Popen([path, "-p", work + "/", "-c", str(conf)])
        try:
            for _ in range(100):
                if proc.poll() is not None:
                    raise RuntimeError("nginx exited before starting")
                try:
                    socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                    break
                except OSError:
                    time.sleep(0.02)
            else:
                raise TimeoutError("nginx startup timed out")
            yield port
        finally:
            proc.terminate()
            proc.wait(timeout=5)


def post(port, host, path, body):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("POST", path, body, {
            "Host": host, "Content-Type": "application/json", "Origin": "https://" + host,
            "X-Real-IP": "192.0.2.1", "X-Forwarded-For": "192.0.2.1", "Cookie": "secret",
        })
        response = conn.getresponse()
        response.read()
        return response.status
    finally:
        conn.close()


class ProxyTests(unittest.TestCase):
    def test_routing_limiting_and_headers(self):
        from http.server import ThreadingHTTPServer
        path = shutil.which("nginx")
        if not path:
            self.skipTest("nginx not installed")
        rpc = ThreadingHTTPServer(("127.0.0.1", 0), MockNode)
        faucet = ThreadingHTTPServer(("127.0.0.1", 0), MockNode)
        for node in (rpc, faucet):
            node.response = b'{"result": true}'
            node.received = []
        with (background(rpc) as first, background(faucet) as second,
              nginx(path, first, second) as port):
            data = encode("system_health")
            self.assertEqual(post(port, "rpc.example.org", "/", data), 200)
            self.assertEqual(post(port, "faucet.example.org", "/claim", b"{}"), 200)
            self.assertEqual(post(port, "faucet.example.org", "/claim", b"A" * 513), 413)
            self.assertEqual(post(port, "rpc.example.org", "/", b"A" * 4097), 413)
            self.assertEqual(post(port, "rpc.example.org", "/claim", b"{}"), 404)
            self.assertEqual(post(port, "faucet.example.org", "/private", b"{}"), 404)
            self.assertEqual(post(port, "other.example.org", "/", b"{}"), 404)
            self.assertEqual(rpc.received[0][0], json.loads(data))
            self.assertEqual(faucet.received[0][1]["Origin"], "https://faucet.example.org")
            for node, host in ((rpc, "rpc.example.org"), (faucet, "faucet.example.org")):
                self.assertEqual(len(node.received), 1)
                headers = node.received[0][1]
                self.assertEqual(headers["Host"], host)
                self.assertEqual(headers.get_all("X-Real-IP"), ["127.0.0.1"])
                self.assertNotIn("X-Forwarded-For", headers)
                self.assertNotIn("Cookie", headers)
                self.assertEqual(headers["Content-Type"], "application/json")


if __name__ == "__main__":
    unittest.main()
