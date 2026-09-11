"""Loopback-only showcase server. RPC access is read-only and fixed to four dev nodes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import threading
import time
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
PORTS = (9945, 9946, 9950, 9951)
READ_METHODS = {'system_health', 'chain_getHeader', 'chain_getFinalizedHead',
                'chain_getBlockHash', 'state_getStorage'}
cache_lock = threading.Lock()
cache = None


def rpc(port, method, params=None):
    assert port in PORTS and method in READ_METHODS
    request = Request(f'http://127.0.0.1:{port}',
                      json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method,
                                  'params': params or []}).encode(),
                      {'Content-Type': 'application/json'})
    with urlopen(request, timeout=3) as response:
        value = json.load(response)
    if 'error' in value:
        raise RuntimeError('RPC read failed')
    return value['result']


def compact(data, offset=0):
    first = data[offset]
    mode = first & 3
    if mode < 3:
        size = (1, 2, 4)[mode]
        return int.from_bytes(data[offset:offset + size], 'little') >> 2, offset + size
    size = (first >> 2) + 4
    return int.from_bytes(data[offset + 1:offset + 1 + size], 'little'), offset + size + 1


def observe(head_key):
    def node(port):
        best = rpc(port, 'chain_getHeader')
        finalized_hash = rpc(port, 'chain_getFinalizedHead')
        finalized = rpc(port, 'chain_getHeader', [finalized_hash])
        health = rpc(port, 'system_health')
        return {'best': int(best['number'], 16), 'finalized': int(finalized['number'], 16),
                'peers': health['peers'], 'syncing': health['isSyncing']}
    with ThreadPoolExecutor(max_workers=4) as pool:
        nodes = list(pool.map(node, PORTS))
    anchor_number = min(nodes[0]['finalized'], nodes[1]['finalized'])
    anchor_hash = rpc(9945, 'chain_getBlockHash', [anchor_number])
    assert anchor_hash == rpc(9946, 'chain_getBlockHash', [anchor_number])
    raw = rpc(9945, 'state_getStorage', [head_key, anchor_hash])
    assert raw == rpc(9946, 'state_getStorage', [head_key, anchor_hash])
    data = bytes.fromhex(raw[2:])
    length, offset = compact(data)
    header_bytes = data[offset:]
    assert len(header_bytes) == length
    number, _ = compact(header_bytes, 32)
    block_hash = '0x' + hashlib.blake2b(header_bytes, digest_size=32).hexdigest()
    header = rpc(9950, 'chain_getHeader', [block_hash])
    assert header and header == rpc(9951, 'chain_getHeader', [block_hash])
    assert int(header['number'], 16) == number
    return {'available': True, 'observed_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'nodes': nodes, 'relay_finalized_parachain':
            {'number': number, 'hash': block_hash, 'relay_number': anchor_number, 'relay_hash': anchor_hash}}


def collector(head_key):
    global cache
    while True:
        try:
            value = observe(head_key)
        except Exception:
            value = {'available': False, 'observed_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
        with cache_lock:
            cache = value
        time.sleep(5)


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def do_GET(self):
        route = unquote(urlsplit(self.path).path)
        if route == '/api/live':
            with cache_lock:
                value = cache or {'available': False}
            payload = json.dumps(value).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        permitted = route in ('/', '/index.html', '/style.css', '/app.js', '/evidence.json', '/commits.json')
        path = (ROOT / route.lstrip('/')).resolve()
        if path.is_relative_to(ROOT / 'evidence') and path.suffix in ('.json', '.log'):
            permitted = True
        if route in ('/exports/enomt-showcase.png', '/exports/enomt-showcase.mp4'):
            permitted = True
        if not permitted or not path.is_relative_to(ROOT):
            self.send_error(404)
            return
        super().do_GET()

    def do_HEAD(self):
        self.send_error(405)

    def end_headers(self):
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
        super().end_headers()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8792)
    parser.add_argument('--bin-dir', default='/mnt/d/CodexBuilds/enomt-parachain/bin')
    parser.add_argument('--static', action='store_true', help='Disable live RPC collection')
    args = parser.parse_args()
    if not args.static:
        key = subprocess.check_output([str(Path(args.bin_dir) / 'enomt-para-tx'), 'relay-head-key'], text=True).strip()
        threading.Thread(target=collector, args=(key,), daemon=True).start()
    print(f'Showcase: http://127.0.0.1:{args.port}', flush=True)
    ThreadingHTTPServer(('127.0.0.1', args.port), Handler).serve_forever()
