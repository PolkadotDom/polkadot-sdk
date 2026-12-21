'use strict';

// Offline replay of Polkadot 2.7.2. Every encoded storage layout below is release-specific.
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { run_task, get_runtime_version } = require('@acala-network/chopsticks-executor');
const { blake2AsHex, xxhashAsHex } = require('@polkadot/util-crypto');

const height = 34_405_948;
const block = '0x9c059565e6ece08c4376475eabcb9313efefdaabed4312bae361bbefa26f27ac';
const codeHash = '0x940b42cf86ff353d581cfe808c128028897e5dd1cbe000a3bd32afea97eac864';
const snapshotHash = '59e24ebc0ed9939bf38081a6f3bf95c065e800bf5f5a2a582878ba8c2fb083c5';
const raw = fs.readFileSync(path.join(__dirname, 'snapshot.json'), 'utf8').replaceAll('\r\n', '\n');
assert.equal(createHash('sha256').update(raw).digest('hex'), snapshotHash);
const snapshot = JSON.parse(raw);

const trim = value => value.slice(2);
const le = (number, bytes = 4) => Buffer.from(
	BigInt(number).toString(16).padStart(bytes * 2, '0'), 'hex'
).reverse().toString('hex');
const compact = n => n < 64 ? le(n * 4, 1) : n < 16384 ? le(n * 4 + 1, 2) : le(n * 4 + 2);
const bytes = value => compact(value.length / 2) + value;
const h = name => trim(xxhashAsHex(name, 128));
const concat = k => trim(xxhashAsHex('0x' + k, 64)) + k;
const key = (pallet, item, ...args) => '0x' + h(pallet) + h(item) + args.map(concat).join('');
const account = id => key('System', 'Account') + trim(blake2AsHex('0x' + id, 128)) + id;

const paraId = 424242;
const para = le(paraId);
const sovereign = '70617261' + para + '00'.repeat(24);
const manager = 'ab'.repeat(32);
const deposit = 32_458_260_000_000n;
const cap = 100_000_000;
const fee = 29_359_355n;
const ed = 10_000_000_000n;
const balance = (free, reserved = 0n) => '0x' + le(0) + le(reserved ? 1 : 0) + le(1) + le(0)
	+ le(free, 16) + le(reserved, 16) + le(0, 16) + le(1n << 127n, 16);
const origin = '0000' + para; // AggregateMessageOrigin::Ump(UmpQueueId::Para(id))
const session = 14_399;
const keys = {
	current: key('ParasShared', 'CurrentSessionIndex'),
	actions: key('Paras', 'ActionsQueue', le(session + 2)),
	buffered: key('Initializer', 'BufferedSessionChanges'),
	code: key('Paras', 'CurrentCodeHash', para),
	pastCode: key('Paras', 'PastCodeHash', para + le(height + 1)),
	manager: account(manager),
	sovereign: account(sovereign),
	info: key('Registrar', 'Paras', para),
	other: key('Registrar', 'Paras', le(paraId + 1)),
	refund: key('Registrar', 'PendingRefunds', para),
	head: key('Paras', 'Heads', para),
	lifecycle: key('Paras', 'ParaLifecycles', para),
	queue: key('MessageQueue', 'ServiceHead'),
	page: key('MessageQueue', 'Pages', origin, le(0)),
	book: key('MessageQueue', 'BookStateFor', origin),
	events: key('System', 'Events'),
	agenda: key('Scheduler', 'Agenda', le(height + 1)),
};
const info = '0x' + manager + le(deposit, 16);
const locked = info + '0101';
const unlocked = info + '0100';
const initial = {
	[keys.code]: '0x' + 'cc'.repeat(32), // Marker for the code history transition.
	[keys.manager]: balance(ed * 5n, deposit),
	[keys.sovereign]: balance(ed + BigInt(cap)),
	[keys.info]: info + '00',
	[keys.head]: '0x' + bytes('00'),
	[keys.lifecycle]: '0x01', // Parathread
	[keys.refund]: null,
	[keys.queue]: null,
	[keys.agenda]: null,
};

// Scheduler fixture with one inline call and explicit Signed(manager) or Root dispatch origin.
function agenda(call, dispatchOrigin = '0001' + manager) {
	return { [keys.agenda]: '0x0401000001' + bytes(call) + '00' + dispatchOrigin };
}

function setHead(n) {
	return agenda('3803' + para + bytes(le(n)), '0000'); // Paras.force_note_new_head
}

function unlock(target = paraId) {
	const dot = '000000' + compact(cap);
	// V5 WithdrawAsset, BuyExecution, Transact(Native), RefundSurplus, DepositAsset, Expect.
	return '05180004' + dot + '13' + dot + '00060000184604' + le(target)
		+ '140d010204000100' + compact(paraId) + '2000';
}

function enqueue(xcm) {
	const length = xcm.length / 2;
	const heap = le(length) + '00' + xcm; // Unprocessed item header and body.
	return {
		[keys.queue]: '0x' + origin,
		[keys.book]: '0x' + le(0) + le(1) + le(1) + '01' + origin + origin + le(1, 8)
			+ le(length, 8),
		[keys.page]: '0x' + le(1) + le(length) + le(0) + le(0) + le(0) + bytes(heap),
	};
}

// Feed the initializer the buffered notification normally produced by session rotation.
// The validator set and required inherent markers are synthetic. The action queue, lifecycle
// and head come exclusively from previous relay calls.
function newSession(index) {
	const validators = '04' + 'cd'.repeat(32);
	return {
		[keys.buffered]: '0x04' + validators + validators + le(index),
		[key('Session', 'Validators')]: '0x' + validators,
		[key('AuthorityDiscovery', 'Keys')]: '0x' + validators,
		[key('ParaSessionInfo', 'AssignmentKeysUnsafe')]: '0x' + validators,
		[key('Timestamp', 'DidUpdate')]: '0x01',
		[key('ParaInherent', 'Included')]: '0x',
	};
}

const header = '0x' + trim(block) + compact(height + 1) + '00'.repeat(65);
const heads = key('Paras', 'Heads');
const relayParents = key('ParasShared', 'AllowedRelayParents');
const inclusions = key('ParasDisputes', 'Included');
const pending = key('ParaInclusion', 'V1'); // PendingAvailability
const results = [];
function read(k) {
	assert(Object.hasOwn(snapshot, k), 'Missing snapshot entry ' + k);
	return snapshot[k] ?? undefined;
}

async function step(wasm, test, state, fixture) {
	const overlay = { ...state, ...fixture };
	const allHeads = Object.keys({ ...snapshot, ...overlay })
		.filter(k => k.startsWith(heads) && overlay[k] !== null).sort();
	const finalize = Object.hasOwn(fixture, keys.buffered);
	const calls = [['Core_initialize_block', [header]]];
	if (finalize) calls.push(['BlockBuilder_finalize_block', []]);
	const result = await run_task({
		wasm, id: 1, calls,
		mockSignatureHost: 0, allowUnresolvedImports: false, runtimeLogLevel: 1, storageProofSize: 0,
	}, {
		async getStorage(k) {
			return Object.hasOwn(overlay, k) ? overlay[k] ?? undefined : read(k);
		},
		async getNextKey(prefix, k) {
			// The harness has the complete Heads prefix. Stop at the end of this map.
			if (prefix === '0x' && k.startsWith(heads)) return allHeads.find(x => x > k);
			// Model empty relay-parent and dispute history and no pending candidates.
			if (finalize && (prefix.startsWith(relayParents) || prefix.startsWith(inclusions)
				|| k.startsWith(pending))) return undefined;
			return read(prefix + '::' + k);
		},
	});
	if (result.Error) throw Error(result.Error);
	if (finalize) assert(result.Call.result.startsWith(block + compact(height + 1)));
	else assert.equal(result.Call.result, '0x00');
	const diff = Object.fromEntries(result.Call.storageDiff.map(([k, v]) => [k, v ?? null]));
	if (finalize) assert.equal(diff[keys.buffered], null, 'Session notification not consumed');
	else assert(diff[keys.events], 'No events');
	const changes = {};
	for (const [name, k] of Object.entries(keys)) {
		if (Object.hasOwn(diff, k) && name !== 'agenda') changes[name] = diff[k];
	}
	results.push({ test, changes });
	// Carry forward only the selected account, registration, session and queue state.
	const next = { ...state };
	for (const k of Object.values(keys)) {
		if (k === keys.agenda || k === keys.events) continue;
		if (Object.hasOwn(diff, k)) next[k] = diff[k];
		else if (Object.hasOwn(overlay, k)) next[k] = overlay[k];
	}
	return { next, events: diff[keys.events] };
}

function processed(events, xcm, success, weight = '82ab3a584970') {
	// MessageQueue.Processed(id, origin, weight_used, success), with no topics.
	const id = trim(blake2AsHex('0x' + xcm));
	assert(events.endsWith('026401' + id + origin + weight + (success ? '01' : '00') + '00'));
}

async function main() {
	assert.equal(process.argv.length, 3, 'Usage: node replay.cjs /path/to/relay.wasm');
	const wasm = '0x' + fs.readFileSync(process.argv[2]).toString('hex');
	assert.equal(wasm.length, 2 + 2 * 1_608_660);
	assert.equal(blake2AsHex(wasm), codeHash);
	const { specVersion } = await get_runtime_version(wasm);
	assert.equal(specVersion, 2_007_002);

	assert.equal(snapshot[keys.current], '0x' + le(session));
	assert.equal(snapshot[keys.actions], null);

	const first = await step(wasm, 'first head locks manager', initial, setHead(1));
	const before = first.next;
	assert.equal(before[keys.info], locked);
	assert.equal(before[keys.head], '0x1001000000');

	// The following four controls branch independently from the locked state.
	// Scheduler.Dispatched at task (height + 1, 0), no ID, Err.
	const rejected = '0x04020102' + le(height + 1) + le(0) + '0001';
	const direct = await step(wasm, 'manager cannot unlock', before, agenda('4604' + para));
	assert.equal(direct.events, rejected + '0200'); // BadOrigin
	assert.equal(direct.next[keys.info], locked);

	const deregister = agenda('4602' + para);
	const denied = await step(wasm, 'locked manager cannot deregister', before, deregister);
	assert.equal(denied.events, rejected + '03460a00000000'); // ParaLocked
	assert.equal(denied.next[keys.info], locked);
	assert.equal(denied.next[keys.refund], null);
	assert.equal(denied.next[keys.manager], initial[keys.manager]);

	const wrong = unlock(paraId + 1);
	const mismatch = await step(wasm, 'other locked ID rejects UMP', before, {
		...enqueue(wrong), [keys.other]: locked,
	});
	processed(mismatch.events, wrong, false);
	assert.equal(mismatch.next[keys.info], locked);
	assert.equal(mismatch.next[keys.other], locked);

	const message = unlock();
	const unfunded = await step(wasm, 'unfunded UMP fails', before, {
		...enqueue(message), [keys.sovereign]: null,
	});
	processed(unfunded.events, message, false, '22b6881e2538');
	assert.equal(unfunded.next[keys.info], locked);

	const success = await step(wasm, 'paid UMP removes lock', before, enqueue(message));
	processed(success.events, message, true);
	assert.equal(success.next[keys.info], unlocked);
	assert.equal(success.next[keys.queue], null);
	assert.equal(success.next[keys.page], null);
	assert.equal(success.next[keys.sovereign], balance(ed + BigInt(cap) - fee));

	const later = await step(wasm, 'later head preserves unlock', success.next, setHead(5));
	assert.equal(later.next[keys.head], '0x1005000000');
	assert.equal(later.next[keys.info], unlocked);

	const start = await step(wasm, 'manager requests offboarding', later.next, deregister);
	const action = '0x04' + para;
	assert.equal(start.next[keys.actions], action);
	assert.equal(start.next[keys.info], null);
	assert.equal(start.next[keys.refund], unlocked);
	assert.equal(start.next[keys.lifecycle], '0x05'); // OffboardingParathread
	assert.equal(start.next[keys.manager], initial[keys.manager]);

	const early = await step(wasm, 'premature refund rejected', start.next, deregister);
	assert.equal(early.events, rejected + '03460700000000'); // CannotDeregister
	assert.equal(early.next[keys.refund], unlocked);
	assert.equal(early.next[keys.manager], initial[keys.manager]);

	const wait = await step(wasm, 'first session keeps action pending', start.next,
		newSession(session + 1));
	assert.equal(wait.next[keys.current], '0x' + le(session + 1));
	assert.equal(wait.next[keys.actions], action);
	assert.equal(wait.next[keys.head], later.next[keys.head]);
	assert.equal(wait.next[keys.code], initial[keys.code]);
	assert.equal(wait.next[keys.lifecycle], '0x05');
	assert.equal(wait.next[keys.refund], unlocked);
	const retry = await step(wasm, 'still too early after one session', wait.next, deregister);
	assert.equal(retry.events, early.events);
	assert.equal(retry.next[keys.refund], unlocked);
	assert.equal(retry.next[keys.manager], initial[keys.manager]);

	const clean = await step(wasm, 'second session executes offboarding', wait.next,
		newSession(session + 2));
	assert.equal(clean.next[keys.current], '0x' + le(session + 2));
	for (const k of [keys.actions, keys.head, keys.lifecycle, keys.code]) {
		assert.equal(clean.next[k], null);
	}
	assert.equal(clean.next[keys.pastCode], initial[keys.code]);
	assert.equal(clean.next[keys.refund], unlocked);
	assert.equal(clean.next[keys.manager], initial[keys.manager]);

	const final = await step(wasm, 'manager claims reserve after cleanup', clean.next,
		deregister);
	assert.equal(final.next[keys.refund], null);
	assert.equal(final.next[keys.manager], balance(ed * 5n + deposit));
	assert(final.events.includes('020505' + manager + le(deposit, 16))); // Balances.Unreserved

	console.log(JSON.stringify({
		height, block, specVersion, codeHash, snapshotHash, session, paraId, keys, initial,
		xcm: '0x' + message, wrongTargetXcm: '0x' + wrong,
		feePlancks: String(fee), releasedPlancks: String(deposit), results,
	}, null, '\t'));
}

main().catch(error => {
	console.error(error);
	process.exitCode = 1;
});
