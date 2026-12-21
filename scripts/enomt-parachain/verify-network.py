"""Check relay-finalized parachain inclusion, follower agreement and signed transfers.

Run against the network created by launch.sh; this script never stops or deletes nodes.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import time
import urllib.request

ALICE = '5GrwvaEF5zXb26Fz9rcQpDWS57CtERHpNehXCPcNoHGKutQY'

spec = importlib.util.spec_from_file_location(
    'binding', Path(__file__).with_name('bind-pvf-inputs.py'))
binding = importlib.util.module_from_spec(spec)
spec.loader.exec_module(binding)
compact = binding.compact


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


def finalized_transfer_path(latest, baseline_height, transaction):
    """Link the transfer header to relay HeadData and compare both nodes' block bodies."""
    candidate_hash = latest['parachain_hash']
    path = []
    for height in range(latest['parachain_number'], baseline_height, -1):
        response = rpc(9950, 'chain_getBlock', [candidate_hash])
        if not response:
            return None
        block = response['block']
        header = block['header']
        if (binding.block_hash(binding.header_bytes(header)) != candidate_hash
                or int(header['number'], 16) != height):
            raise AssertionError('Transfer ancestry differs from relay-finalized head')
        path.append({'hash': candidate_hash, 'header': header})
        if transaction in block['extrinsics']:
            follower = rpc(9951, 'chain_getBlock', [candidate_hash])
            if not follower:
                return None
            if follower['block'] != block:
                raise AssertionError('Follower disagrees on transfer block')
            return path
        candidate_hash = header['parentHash']
    return None


def is_bound_witness(proof, transfer_hash):
    return (proof.get('at') == transfer_hash and isinstance(proof.get('proof'), dict)
            and set(proof['proof']) == {'Nomt'})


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
        if not condition:
            raise AssertionError(label)
        result['checks'].append(label)
        print(f'PASS {label}', flush=True)

    def included():
        heights = []
        for port in (9945, 9946):
            finalized = rpc(port, 'chain_getFinalizedHead')
            header = rpc(port, 'chain_getHeader', [finalized])
            if binding.block_hash(binding.header_bytes(header)) != finalized:
                raise AssertionError('Relay header does not match finalized hash')
            heights.append(int(header['number'], 16))
        relay_number = min(heights)
        relay_hash = rpc(9945, 'chain_getBlockHash', [relay_number])
        if rpc(9946, 'chain_getBlockHash', [relay_number]) != relay_hash:
            raise AssertionError('Relay validators disagree on finalized hash')
        raw = rpc(9945, 'state_getStorage', [head_key, relay_hash])
        if raw is None:
            return None
        if raw != rpc(9946, 'state_getStorage', [head_key, relay_hash]):
            raise AssertionError('Relay validators disagree on finalized HeadData')
        data = binding.unhex(raw)
        header, end = binding.vector(data, limit=65536)
        if end != len(data):
            raise AssertionError('Malformed relay HeadData')
        number, _ = compact(header, 32)
        block_hash = binding.block_hash(header)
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
        check('collator and follower agree on relay-finalized header',
              collator_header == follower_header
              and binding.block_hash(binding.header_bytes(collator_header)) == block_hash)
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
        if result['transaction_hash'] != binding.block_hash(binding.unhex(transaction)):
            raise AssertionError('Submission hash differs from signed transfer')

        def find_finalized_transaction():
            latest = included()
            if not latest:
                return None
            path = finalized_transfer_path(latest, baseline['parachain_number'], transaction)
            return (path, latest) if path else None

        path, finalized = wait_for('signed transfer is in relay-finalized candidate',
                                   find_finalized_transaction, args.timeout)
        transfer_hash, transfer_header = path[-1]['hash'], path[-1]['header']
        result['inclusion_path'] = path
        result['transfer_block'] = transfer_hash
        result['finalized_inclusion'] = finalized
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
        check('state proof uses NOMT witness', is_bound_witness(proof, transfer_hash))
        (output / 'transfer-proof.json').write_text(json.dumps(proof, indent=2))
        (output / 'transfer-header.json').write_text(json.dumps(transfer_header, indent=2))
        witness_file = output / 'transfer-witness.json'
        witness_file.write_text(json.dumps(proof['proof']['Nomt']))
        state_root = transfer_header['stateRoot']
        result['proof_inputs'] = {'account_key': bob_key, 'account_value': after,
                                  'absence_key': absent_key, 'state_root': state_root}
        for label, key, expected in [
            ('offline proof authenticates balance against relay-finalized root', bob_key, after),
            ('offline proof authenticates absent key', absent_key, 'absent'),
        ]:
            output_text = subprocess.check_output(
                [verifier, state_root, key, expected, str(witness_file)], text=True)
            check(label, output_text.strip() == 'verified')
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
