"""Loopback-only test token faucet for the e-NOMT parachain. See README.md."""
import argparse
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from contextlib import closing, nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
ASSETS = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/app.js": ("app.js", "text/javascript")}
ALICE = "5GrwvaEF5zXb26Fz9rcQpDWS57CtERHpNehXCPcNoHGKutQY"
HASH = re.compile(r"0x[0-9a-f]{64}")
ADDRESS = re.compile(r"5[1-9A-HJ-NP-Za-km-z]{47}")
DAY = 86400
UNIT = 10**12
RPC_LIMIT = 2 * 1024 * 1024


class Refused(Exception):
    """A public error message, safe to send to the browser."""


def rpc(port, method, *params):
    # Never honor proxy environment variables, RPC-supplied redirects or user URLs.
    payload = json.dumps(dict(jsonrpc="2.0", id=1, method=method, params=params))
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as conn:
        conn.request("POST", "/", payload, {"Content-Type": "application/json"})
        response = conn.getresponse()
        raw = response.read(RPC_LIMIT + 1)
        if response.status != 200 or len(raw) > RPC_LIMIT:
            raise RuntimeError(f"Unexpected RPC response for {method}")
        data = json.loads(raw)
        if (data.get("jsonrpc") != "2.0" or data.get("id") != 1
                or "error" in data or "result" not in data):
            raise RuntimeError(f"RPC failed for {method}")
        return data["result"]


def open_seed(path):
    """Pass the validated file descriptor directly to the signer, never via argv."""
    if not hasattr(os, "O_NOFOLLOW") or path.resolve().is_relative_to(HERE):
        raise ValueError("use a private seed file outside the faucet tree on Linux")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    seed = os.fdopen(fd, "rb")
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o077 or not 66 <= info.st_size <= 68):
        seed.close()
        raise ValueError("seed must be an owner-only file containing a 0x-prefixed 32-byte seed")
    return seed


def client_network(value):
    ip = ipaddress.ip_address(value)
    if ip.version == 6:
        if not ip.ipv4_mapped:
            return str(ipaddress.ip_network((ip, 64), strict=False))
        ip = ip.ipv4_mapped
    return str(ip)


class Faucet:
    def __init__(self, args, seed):
        self.args = args
        self.seed = seed
        self.lock = threading.Lock()
        self.origin = args.public_origin or f"http://127.0.0.1:{args.port}"
        self.host = urlsplit(self.origin).netloc
        self.sender = ALICE if args.local_alice else self.signer("faucet-account")
        if not ADDRESS.fullmatch(self.sender) or (not args.local_alice and self.sender == ALICE):
            raise ValueError("invalid faucet account")
        self.sender_key = self.signer("account-key", self.sender)
        self.version = self.signer("faucet-version")
        self.check_chain()
        with closing(sqlite3.connect(args.db)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS claims (ts INTEGER, account TEXT, "
                       "client BLOB, tx TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS salt (id INTEGER PRIMARY KEY, key BLOB)")
            db.execute("INSERT OR IGNORE INTO salt VALUES (1, ?)", (os.urandom(32),))
            self.salt = db.execute("SELECT key FROM salt WHERE id = 1").fetchone()[0]

    def signer(self, command, *args):
        stdin = subprocess.DEVNULL
        if command in ("faucet-sign", "faucet-account"):
            self.seed.seek(0)
            stdin = self.seed
        result = subprocess.run([self.args.signer, command, *map(str, args)], stdin=stdin,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                check=True, timeout=5)
        return result.stdout.decode("ascii").strip()

    def rpc(self, method, *params):
        return rpc(self.args.rpc_port, method, *params)

    def check_chain(self):
        if self.rpc("chain_getBlockHash", 0) != self.args.genesis:
            raise RuntimeError("RPC genesis does not match the configured parachain")
        chain_type = self.rpc("system_chainType")
        if self.args.local_alice and chain_type not in ("Local", "Development"):
            raise RuntimeError("local Alice requires a development chain")
        if self.args.public_origin and (self.args.local_alice or chain_type != "Live"):
            raise RuntimeError("public origins require a dedicated signer and a live chain spec")
        version = self.rpc("state_getRuntimeVersion")
        value = f"{version['specName']} {version['specVersion']} {version['transactionVersion']}"
        if value != self.version:
            raise RuntimeError("rebuild the signer for this runtime")

    def prepare(self, address):
        try:
            account_key = self.signer("account-key", address)
        except subprocess.CalledProcessError:
            raise Refused(400, "Check your SS58 address and use prefix 42.") from None
        self.check_chain()
        if self.rpc("system_health")["isSyncing"]:
            raise Refused(503, "The node is syncing. Please try again later.")
        checkpoint = self.rpc("chain_getFinalizedHead")
        if not HASH.fullmatch(checkpoint):
            raise RuntimeError("invalid finalized hash")
        height = int(self.rpc("chain_getHeader", checkpoint)["number"], 16)
        best = int(self.rpc("chain_getHeader")["number"], 16)
        if not 0 < height <= best < height + 32:
            raise Refused(503, "Waiting for a recent finalized block.")
        state = self.rpc("state_getStorage", self.sender_key)
        # AccountInfo<u32, AccountData<u128>> has four u32 fields before free.
        raw = bytes.fromhex(state[2:]) if state else b""
        if len(raw) < 32 or int.from_bytes(raw[16:32], "little") < 2 * UNIT:
            raise Refused(503, "The faucet needs a refill.")
        nonce = self.rpc("system_accountNextIndex", self.sender)
        if nonce != int.from_bytes(raw[:4], "little"):
            raise Refused(503, "The previous transfer is pending. Try again in a minute.")
        command = "dev-sign" if self.args.local_alice else "faucet-sign"
        tx = self.signer(command, self.args.genesis, nonce, height, checkpoint,
                         address, self.sender)
        if not re.fullmatch("0x(?:[0-9a-f]{2}){100,512}", tx):
            raise RuntimeError("invalid signed transfer")
        return tx, account_key

    def claim(self, address, client):
        if not isinstance(address, str) or not ADDRESS.fullmatch(address) or address == self.sender:
            raise Refused(400, "Enter a different account in SS58 format with prefix 42.")
        client_id = hashlib.blake2b(client.encode(), key=self.salt, digest_size=16).digest()
        if not self.lock.acquire(blocking=False):
            raise Refused(429, "The faucet is busy. Please try again in a minute.")
        try:
            with closing(sqlite3.connect(self.args.db)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                now = int(time.time())
                db.execute("DELETE FROM claims WHERE ts <= ?", (now - DAY,))
                if db.execute("SELECT 1 FROM claims WHERE account = ? OR client = ?",
                              (address, client_id)).fetchone():
                    raise Refused(429, "One request per account and network every 24 hours.")
                count, latest = db.execute("SELECT COUNT(*), MAX(ts) FROM claims").fetchone()
                if count >= self.args.daily_limit:
                    raise Refused(429, "The daily faucet budget is exhausted.")
                if latest is not None and now - latest < 15:
                    raise Refused(429, "Please wait 15 seconds between faucet transfers.")
                tx, key = self.prepare(address)
                digest = hashlib.blake2b(bytes.fromhex(tx[2:]), digest_size=32).hexdigest()
                tx_hash = "0x" + digest
                db.execute("INSERT INTO claims VALUES (?, ?, ?, ?)",
                           (int(time.time()), address, client_id, tx_hash))
            # Commit the quota before touching the pool. Timeouts may still land on chain.
            try:
                if self.rpc("author_submitExtrinsic", tx) != tx_hash:
                    raise RuntimeError("unexpected transaction hash")
            except Exception as error:
                print("Submission uncertain:", tx_hash, type(error).__name__, file=sys.stderr)
                message = ("Submission uncertain. Check your balance before retrying. "
                           "This request counts towards your daily allowance. " + tx_hash)
                raise Refused(503, message) from None
            return {"status": "submitted", "hash": tx_hash, "accountKey": key}
        finally:
            self.lock.release()


class Handler(BaseHTTPRequestHandler):
    server_version = "e-NOMT"
    sys_version = ""
    timeout = 6

    def log_message(self, *args):
        pass  # Keep client addresses, paths and request bodies out of the service logs.

    def respond(self, status, content, mime="application/json"):
        if mime == "application/json":
            content = json.dumps(content).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; "
                         "base-uri 'none'; form-action 'none'; object-src 'none'")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        app = self.server.app
        if self.headers.get_all("Host") != [app.host]:
            return self.respond(403, {"error": "Invalid host."})
        if self.path == "/config":
            return self.respond(200, {"genesis": app.args.genesis, "sender": app.sender,
                                      "dailyLimit": app.args.daily_limit})
        if self.path in ASSETS:
            name, mime = ASSETS[self.path]
            return self.respond(200, (HERE / name).read_bytes(), mime)
        self.respond(404, {"error": "Unknown route."})

    def do_POST(self):
        app = self.server.app
        if (self.path != "/claim" or self.headers.get_all("Host") != [app.host]
                or self.headers.get_all("Origin") != [app.origin]):
            return self.respond(403, {"error": "Open the faucet at its configured origin."})
        try:
            if (self.headers.get_content_type() != "application/json"
                    or len(self.headers.get_all("Content-Length", [])) != 1
                    or "Transfer-Encoding" in self.headers):
                raise ValueError
            size = int(self.headers["Content-Length"])
            if not 0 < size <= 512:
                raise ValueError
            ip = self.client_address[0]
            if app.args.public_origin:
                ip, = self.headers.get_all("X-Real-IP", [])
            client = client_network(ip)
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict) or set(data) != {"address"}:
                raise ValueError
        except (ValueError, RecursionError):
            return self.respond(400, {"error": "Invalid request."})
        try:
            result = app.claim(data["address"], client)
        except Refused as error:
            status, message = error.args
            return self.respond(status, {"error": message})
        except Exception as error:
            print("Claim failed:", type(error).__name__, file=sys.stderr)
            return self.respond(503, {"error": "Faucet unavailable. Please try again later."})
        self.respond(202, result)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--genesis", required=True, help="pinned parachain block zero hash")
    parser.add_argument("--db", required=True, type=Path, help="persistent SQLite file")
    parser.add_argument("--signer", type=Path, default=Path.home() / ".cache/enomt-parachain/bin"
                        / "enomt-para-tx")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--rpc-port", type=int, default=9951)
    parser.add_argument("--daily-limit", type=int, default=100, help="rolling 24h claim budget")
    parser.add_argument("--public-origin", help="dedicated HTTPS origin behind a trusted proxy")
    signing = parser.add_mutually_exclusive_group(required=True)
    signing.add_argument("--seed-file", type=Path)
    signing.add_argument("--local-alice", action="store_true", help="local harness only")
    args = parser.parse_args(argv)
    if not HASH.fullmatch(args.genesis) or not 1 <= args.daily_limit <= 1000:
        parser.error("expected a lowercase block hash and a budget between 1 and 1000 UNIT")
    if args.public_origin and (args.local_alice or not re.fullmatch(
            r"https://[a-z0-9.-]+(:[0-9]+)?", args.public_origin)):
        parser.error("a public faucet requires a dedicated seed and an HTTPS origin without a path")
    if not (0 < args.port < 65536 and 0 < args.rpc_port < 65536):
        parser.error("invalid port")
    if args.db.is_symlink() or args.db.resolve().is_relative_to(HERE):
        parser.error("use a dedicated database outside the faucet tree")
    args.signer = args.signer.resolve(strict=True)
    return args


def main():
    args = parse_args()
    os.umask(0o077)
    with open_seed(args.seed_file) if args.seed_file else nullcontext() as seed:
        app = Faucet(args, seed)
        with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
            server.app = app
            print(f"Serving {app.origin} for {app.sender} on {args.genesis}", flush=True)
            server.serve_forever()


if __name__ == "__main__":
    main()
