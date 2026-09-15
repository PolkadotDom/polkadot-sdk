"""Check relay-finalized parachain inclusion, follower agreement and signed transfers.

Run against the network created by launch.sh; this script never stops or deletes nodes.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time
import urllib.request

ALICE = '5GrwvaEF5zXb26Fz9rcQpDWS57CtERHpNehXCPcNoHGKutQY'


def rpc(port, method, params=None):
    payload = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or []}).encode()
    req = urllib.request.Request(f'http://127.0.0.1:{port}', payload, {'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=10) as response:
        result = json.load(response)
    if 'error' in result:
        raise RuntimeError(result['error'])
    return result['result']


def wait_for(label, predicate, timeout):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            value = predicate()
            if value:
                print(f'PASS {label}', flush=True)
                return value
        except (OSError, RuntimeError, ValueError) as error:
            last = str(error)
        time.sleep(2)
    raise AssertionError(f'Timeout: {label}; last error: {last}')


def compact(data, offset=0):
    first = data[offset]
    mode = first & 3
    if mode < 3:
        size = (1, 2, 4)[mode]
        return int.from_bytes(data[offset:offset + size], 'little') >> 2, offset + size
    size = (first >> 2) + 4
    return int.from_bytes(data[offset + 1:offset + 1 + size], 'little'), offset + size + 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--bin-dir', default=str(Path.home() / '.cache/enomt-parachain/bin'))
    parser.add_argument('--out', required=True)
    parser.add_argument('--timeout', type=int, default=900)
    parser.add_argument('--minimum-height', type=int, default=4)
    args = parser.parse_args()
    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)
    signer = str(Path(args.bin_dir) / 'enomt-para-tx')
    verifier = str(Path(args.bin_dir) / 'enomt-para-proof')
    encode = lambda *words: subprocess.check_output([signer, *map(str, words)], text=True).strip()
    head_key = encode('relay-head-key')
    result = {'passed': False, 'checks': []}

    def check(label, condition):
        assert condition, label
        result['checks'].append(label)
        print(f'PASS {label}', flush=True)

    def included():
        relay_hash = rpc(9945, 'chain_getFinalizedHead')
        relay_header = rpc(9945, 'chain_getHeader', [relay_hash])
        relay_number = int(relay_header['number'], 16)
        peer_finalized = rpc(9946, 'chain_getHeader', [rpc(9946, 'chain_getFinalizedHead')])
        if int(peer_finalized['number'], 16) < relay_number:
            return None
        if rpc(9946, 'chain_getBlockHash', [relay_number]) != relay_hash:
            raise AssertionError('Relay validators disagree on finalized hash')
        raw = rpc(9945, 'state_getStorage', [head_key, relay_hash])
        if raw is None:
            return None
        data = bytes.fromhex(raw[2:])
        length, start = compact(data)
        header = data[start:]
        assert len(header) == length, 'Malformed relay HeadData'
        number, _ = compact(header, 32)
        block_hash = '0x' + hashlib.blake2b(header, digest_size=32).hexdigest()
        return {'relay_finalized_hash': relay_hash, 'relay_finalized_number': relay_number,
                'parachain_hash': block_hash, 'parachain_number': number}

    def included_at_least(number):
        data = included()
        return data if data and data['parachain_number'] >= number else None

    try:
        for port in (9945, 9946, 9950, 9951):
            wait_for(f'RPC {port} available', lambda port=port: rpc(port, 'system_health'), args.timeout)
        baseline = wait_for('relay validators finalize parachain candidates',
                            lambda: included_at_least(args.minimum_height), args.timeout)
        block_hash = baseline['parachain_hash']
        collator_header = rpc(9950, 'chain_getHeader', [block_hash])
        follower_header = wait_for('full follower imports relay-finalized head',
                                  lambda: rpc(9951, 'chain_getHeader', [block_hash]), args.timeout)
        check('collator and follower agree on relay-finalized header', collator_header == follower_header)
        genesis = rpc(9950, 'chain_getBlockHash', [0])
        check('NOMT nodes agree on genesis', genesis == rpc(9951, 'chain_getBlockHash', [0]))
        bob_key = encode('account-key', 'bob')
        alice_key = encode('account-key', 'alice')
        prior = rpc(9950, 'state_getStorage', [bob_key, block_hash])
        prior_free = int.from_bytes(bytes.fromhex(prior[2:])[16:32], 'little')
        nonce = rpc(9950, 'system_accountNextIndex', [ALICE])
        value = 1_000_000_000_000
        transaction = encode(genesis, nonce, value)
        result['transaction_hash'] = rpc(9950, 'author_submitExtrinsic', [transaction])
        def find_finalized_transaction():
            latest = included()
            if not latest:
                return None
            candidate_hash = latest['parachain_hash']
            # Traverse the exact head committed by finalized relay storage, rather
            # than accepting a block merely because the collator calls it best.
            for height in range(latest['parachain_number'], baseline['parachain_number'], -1):
                block = rpc(9950, 'chain_getBlock', [candidate_hash])
                if block and transaction in block['block']['extrinsics']:
                    return candidate_hash, latest
                if not block:
                    return None
                candidate_hash = block['block']['header']['parentHash']
            return None
        transfer_hash, finalized = wait_for('signed transfer is in relay-finalized candidate',
                                            find_finalized_transaction, args.timeout)
        result['transfer_block'] = transfer_hash
        result['finalized_inclusion'] = finalized
        wait_for('follower imports transfer candidate', lambda: rpc(9951, 'chain_getHeader', [transfer_hash]), args.timeout)
        after = rpc(9950, 'state_getStorage', [bob_key, transfer_hash])
        check('recipient receives exact amount', int.from_bytes(bytes.fromhex(after[2:])[16:32], 'little') == prior_free + value)
        check('follower independently agrees on recipient state', rpc(9951, 'state_getStorage', [bob_key, transfer_hash]) == after)
        alice_state = rpc(9950, 'state_getStorage', [alice_key, transfer_hash])
        check('signed nonce committed', int.from_bytes(bytes.fromhex(alice_state[2:])[:4], 'little') == nonce + 1)
        for label, bad, expected in [
            ('exact finalized transaction replay rejected', transaction,
             ('outdated', 'already imported', 'temporarily banned')),
            ('different payload with spent nonce rejected', encode(genesis, nonce, value + 1),
             ('outdated',)),
            ('forged signature rejected', encode(genesis, nonce + 1, value, 'invalid-signature'),
             ('bad signature',)),
        ]:
            try:
                rpc(9950, 'author_submitExtrinsic', [bad])
            except RuntimeError as error:
                check(label, any(reason in str(error).lower() for reason in expected))
            else:
                raise AssertionError(label)
        absent_key = '0x656e6f6d743a6d697373696e67'
        proof = rpc(9950, 'state_getReadProof', [[bob_key, absent_key], transfer_hash])
        check('state proof uses NOMT witness', 'Nomt' in proof['proof'])
        (output / 'transfer-proof.json').write_text(json.dumps(proof, indent=2))
        transfer_header = rpc(9950, 'chain_getHeader', [transfer_hash])
        (output / 'transfer-header.json').write_text(json.dumps(transfer_header, indent=2))
        witness_file = output / 'transfer-witness.json'
        witness_file.write_text(json.dumps(proof['proof']['Nomt']))
        state_root = transfer_header['stateRoot']
        for label, key, expected in [
            ('offline proof authenticates balance against relay-finalized root', bob_key, after),
            ('offline proof authenticates absent key', absent_key, 'absent'),
        ]:
            subprocess.run([verifier, state_root, key, expected, str(witness_file)], check=True)
            check(label, True)
        wrong_root = bytearray.fromhex(state_root[2:])
        wrong_root[0] ^= 1
        for label, root, key, expected in [
            ('offline verifier rejects forged account value', state_root, bob_key, '0x00'),
            ('offline verifier rejects unwitnessed absence', state_root, '0x1234', 'absent'),
            ('offline verifier rejects wrong root', '0x' + wrong_root.hex(), bob_key, after),
        ]:
            rejected = subprocess.run([verifier, root, key, expected, str(witness_file)], capture_output=True)
            check(label, rejected.returncode == 1)
        result['passed'] = True
    finally:
        (output / 'network-result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
