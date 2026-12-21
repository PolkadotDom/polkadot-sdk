# Replay the manager lock and refund on Polkadot Wasm

The [recorded run](result.json) contains the selected storage writes and SCALE events for
thirteen cases. The [offline harness](replay.cjs) runs the unchanged [Polkadot 2.7.2][release]
relay Wasm through the Chopsticks executor. All registrations, accounts, balances and
messages used in these cases are synthetic. No keys, signing or transaction submissions
are involved. Never fund these test IDs or accounts.

## Reproduce

From the SDK root on Linux, use Python 3.10+, Node.js 20+ and npm. The recorded run used
Node.js 20.20.2 and npm 10.8.2. Install the pinned dependencies and fetch only public data.

```sh
cd scripts/enomt-parachain/manager-rehearsal
work=$(mktemp -d)
npm ci --ignore-scripts --no-audit --no-fund
python3 -B fetch.py --out "$work/relay.wasm"
node --max-old-space-size=256 replay.cjs "$work/relay.wasm" > "$work/result.json"
diff -u result.json "$work/result.json"
```

[fetch.py](fetch.py) reads an archive RPC at relay height **34,405,948**. Supply
`--relay https://...` to use a different archive. It checks the block hash and reported
finality, compares all 240 storage values, the 88 `Paras.Heads` keys and nine additional
next-key queries against [the snapshot](snapshot.json), and downloads the 1,608,660-byte
compressed `:code`. It also compares the recorded message to the
[preflight encoder](../check-unlock.py). The snapshot contains RPC responses, without
trie proofs or GRANDPA verification. Choose an archive you trust.

The last two commands run offline. To use a separately acquired runtime, pass its
compressed on-chain bytes directly to the Node.js command. The harness checks
the snapshot SHA-256, relay spec 2007002 and [release][release] Blake2-256 code hash
`0x940b42cf86ff353d581cfe808c128028897e5dd1cbe000a3bd32afea97eac864`.
Any failed assertion exits with an error. A successful comparison prints no diff.

## What the replay checks

1. The first synthetic head runs the [registrar hook][hook]. The last field of
   `Registrar.Paras` (shown as `info`) goes from `00` for `None` to `0101` for `Some(true)`.
2. Four independent controls start with that locked registration. A manager-origin unlock
   gets `BadOrigin`, and manager deregistration gets `ParaLocked`. Both a wrong-target
   upward message and an unfunded upward message report unsuccessful processing and
   leave the lock intact. The wrong-target test also checks that the other ID stays locked.
3. The [relay queue][queue] processes the paid, native-origin XCM for ID 424242.
   `MessageQueue.Processed` reports success. The queue empties, the sovereign free balance
   falls by 29,359,355 plancks and the registration ends in `0100` for `Some(false)`.
   A second synthetic head updates `Paras.Heads` without changing the registration.
4. In session 14,399 the [first deregistration][refund] moves the registration to
   `PendingRefunds`, enters `OffboardingParathread` and queues ID 424242 in
   `Paras.ActionsQueue[14401]`. An immediate refund request gets `CannotDeregister`.
5. The [relay initializer][initializer] consumes a synthetic session notification for
   14,400. The head, code hash, lifecycle and queued action persist. A second premature
   refund attempt still gets `CannotDeregister`.
6. With the next notification for 14,401 the [relay cleanup hook][cleanup] consumes the
   queued action, removes the head and lifecycle, and moves the synthetic code hash from
   `CurrentCodeHash` to `PastCodeHash`. The deposit stays reserved until another manager
   deregistration clears the pending refund, emits `Balances.Unreserved` and moves all
   32,458,260,000,000 synthetic plancks from the manager's reserved to free balance.

## Scope

Each case calls `Core_initialize_block` at the same child height with a synthetic header.
Only selected registration, account, head, code, queue and session state carries between cases. The
harness seeds a scheduler entry with a manager dispatch origin for registrar calls, or
Root for `Paras.force_note_new_head`. It supplies the upward message directly to the
queue. The relay Wasm performs dispatch, origin checks, XCM execution and storage writes.
The [parachain runtime test](../../../templates/parachain/runtime/src/tests.rs)
separately checks the block-2 message against the public reference vector for ID 2034.

The two session cases also run `BlockBuilder_finalize_block`. The harness supplies
`Initializer.BufferedSessionChanges`, a synthetic validator, and markers for timestamp and
parachain inherent execution. It treats the allowed relay-parent history, dispute inclusion
history and pending candidate maps as empty. The **relay Wasm** performs offboarding from
the action queued by the first deregistration. No fixture clears the lifecycle or head.

The replay skips registration, PVF validation, coretime scheduling, candidate inclusion,
network delivery, transaction validation, BABE rotation, validator elections and consensus
finality. The synthetic headers are local inputs only. The test cannot guarantee a future
fee, unlock or refund. Continue with the
[live checks](../check-unlock.md) for the intended ID, release and final on-chain state.

[release]: https://github.com/polkadot-fellows/runtimes/releases/tag/v2.7.2
[queue]: https://github.com/polkadot-fellows/runtimes/blob/v2.7.2/relay/polkadot/src/lib.rs#L1248-L1290
[hook]: https://github.com/paritytech/polkadot-sdk/blob/b71d4edae336060ead10664d4e6bc8d78ddc1924/polkadot/runtime/common/src/paras_registrar/mod.rs#L912-L925
[refund]: https://github.com/paritytech/polkadot-sdk/blob/b71d4edae336060ead10664d4e6bc8d78ddc1924/polkadot/runtime/common/src/paras_registrar/mod.rs#L316-L338
[initializer]: https://github.com/paritytech/polkadot-sdk/blob/b71d4edae336060ead10664d4e6bc8d78ddc1924/polkadot/runtime/parachains/src/initializer.rs
[cleanup]: https://github.com/paritytech/polkadot-sdk/blob/b71d4edae336060ead10664d4e6bc8d78ddc1924/polkadot/runtime/parachains/src/paras/mod.rs
