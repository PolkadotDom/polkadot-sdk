"""Small, HTTP-only JSON-RPC gateway for the e-NOMT demonstration follower.

Deploy only behind the accompanying TLS proxy on a dedicated host. It enforces
connection and request limits and replaces X-Real-IP with the actual client IP.
"""
import argparse
from collections import deque
from contextlib import closing
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import re
import threading
import time

MAX_REQUEST = 4096
MAX_RESPONSE = 4 * 1024 * 1024
NO_ARGS = {"system_chain", "system_chainType", "system_name", "system_version",
           "system_health", "system_properties", "chain_getFinalizedHead"}
OPTIONAL_HASH = {"chain_getHeader", "chain_getBlock", "state_getRuntimeVersion",
                 "state_getMetadata"}
HASH = re.compile(r"0x[0-9a-fA-F]{64}")
SS58 = re.compile(r"5[1-9A-HJ-NP-Za-km-z]{47}")
KEY = re.compile(r"0x(?:[0-9a-fA-F]{2}){1,128}")
TX = re.compile(r"0x(?:[0-9a-fA-F]{2}){100,1024}")


def signed_v4(value):
    """Check framing only. The node handles SCALE decoding, call filters and signatures."""
    if not isinstance(value, str) or not TX.fullmatch(value):
        return False
    data = bytes.fromhex(value[2:])
    # In this size range the SCALE compact payload length must use exactly two bytes.
    return (int.from_bytes(data[:2], "little") == ((len(data) - 2) << 2 | 1)
            and data[2] == 0x84)


def allowed(method, params):
    if not isinstance(method, str) or not isinstance(params, list):
        return False
    if method in NO_ARGS:
        return not params
    if method == "chain_getBlockHash":
        return not params or (len(params) == 1 and type(params[0]) is int
                              and 0 <= params[0] < 2**32)
    if method == "system_accountNextIndex":
        return len(params) == 1 and isinstance(params[0], str) and bool(SS58.fullmatch(params[0]))
    if method == "author_submitExtrinsic":
        return len(params) == 1 and signed_v4(params[0])

    def at(block):
        return not block or (len(block) == 1 and isinstance(block[0], str)
                             and bool(HASH.fullmatch(block[0])))

    if method in OPTIONAL_HASH:
        return at(params)
    if not params or not at(params[1:]):
        return False
    if method == "payment_queryInfo":
        return signed_v4(params[0])
    if method == "state_getStorage":
        return isinstance(params[0], str) and bool(KEY.fullmatch(params[0]))
    if method == "state_getReadProof":
        keys = params[0]
        return (isinstance(keys, list) and 1 <= len(keys) <= 4
                and all(isinstance(k, str) and KEY.fullmatch(k) for k in keys)
                and len({k.lower() for k in keys}) == len(keys))
    return False


def unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate field")
    return data


def parse(raw):
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    if not isinstance(data, dict) or data.keys() - {"jsonrpc", "id", "method", "params"}:
        raise ValueError("single requests only")
    ident = data.get("id")
    if not (type(ident) is int and abs(ident) < 2**53
            or isinstance(ident, str) and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,64}", ident)):
        raise ValueError("invalid id")
    if data.get("jsonrpc") != "2.0" or not allowed(data.get("method"), data.get("params", [])):
        raise ValueError("invalid RPC request")
    return data


class Submissions:
    """Bound both the transaction rate and retained quota state across all clients."""

    def __init__(self):
        self.history = deque()
        self.lock = threading.Lock()

    def accept(self, client):
        ip = ipaddress.ip_address(client)
        if ip.version == 6:
            ip = ip.ipv4_mapped or ipaddress.ip_network((ip, 64), strict=False)
        with self.lock:
            now = time.monotonic()
            while self.history and self.history[0][0] <= now - 60:
                self.history.popleft()
            if len(self.history) >= 60 or sum(key == ip for _, key in self.history) >= 5:
                return False
            self.history.append((now, ip))
            return True


def forward(request, port):
    payload = json.dumps(request, allow_nan=False).encode()
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=10)) as conn:
        conn.request("POST", "/", payload, {"Content-Type": "application/json"})
        response = conn.getresponse()
        body = response.read(MAX_RESPONSE + 1)
        if response.status != 200 or len(body) > MAX_RESPONSE:
            raise ValueError("invalid upstream response")
        data = json.loads(body)
        if (not isinstance(data, dict) or data.get("jsonrpc") != "2.0"
                or data.get("id") != request["id"]
                or ("result" in data) == ("error" in data)):
            raise ValueError("invalid upstream RPC envelope")
        if "error" in data:
            # Do not leak node diagnostics to callers.
            data = {"jsonrpc": "2.0", "id": request["id"],
                    "error": {"code": -32000, "message": "Follower rejected request"}}
        return json.dumps(data, allow_nan=False, separators=(",", ":")).encode()


class Handler(BaseHTTPRequestHandler):
    timeout = 8
    server_version = "e-NOMT"
    sys_version = ""

    def log_message(self, *_):
        pass

    def reply(self, status, body=b""):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        try:
            if (self.path != "/" or "Transfer-Encoding" in self.headers
                    or "Content-Encoding" in self.headers
                    or self.headers.get_content_type() != "application/json"):
                return self.reply(400)
            size, = self.headers.get_all("Content-Length", [])
            if not size.isdecimal() or not 1 <= int(size) <= MAX_REQUEST:
                return self.reply(413)
            request = parse(self.rfile.read(int(size)))
            if request["method"] == "author_submitExtrinsic":
                client, = self.headers.get_all("X-Real-IP", [self.client_address[0]])
                if not self.server.submissions.accept(client):
                    return self.reply(429)
        except (ValueError, RecursionError):
            return self.reply(400)
        if not self.server.slots.acquire(blocking=False):
            return self.reply(429)
        try:
            result = forward(request, self.server.follower_port)
        except (ValueError, RecursionError, OSError, http.client.HTTPException):
            return self.reply(502)
        finally:
            self.server.slots.release()
        self.reply(200, result)


def serve(port=8790, follower_port=9951):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.follower_port = follower_port
    server.submissions = Submissions()
    server.slots = threading.BoundedSemaphore(4)
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--genesis", required=True, help="trusted parachain genesis hash")
    args = parser.parse_args()
    if not HASH.fullmatch(args.genesis):
        parser.error("expected 32-byte genesis hash")
    query = {"jsonrpc": "2.0", "id": 1, "method": "chain_getBlockHash", "params": [0]}
    block = forward(query, 9951)
    if json.loads(block).get("result") != args.genesis:
        parser.error("wrong follower genesis")
    with serve() as gateway:
        gateway.serve_forever()
