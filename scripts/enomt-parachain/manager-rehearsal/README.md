# Replay the manager lock and refund on Polkadot Wasm

The [recorded run](result.json) contains the selected storage writes and SCALE events for
ten cases. The [offline harness](replay.cjs) runs the unchanged [Polkadot 2.7.2][release]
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
finality, compares all 138 storage values, the 88 `Paras.Heads` keys and two additional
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
4. The [first deregistration][refund] moves the registration to `PendingRefunds`, enters
   `OffboardingParathread` and leaves the deposit reserved. A premature repeat gets
   `CannotDeregister`. **The harness then clears the lifecycle and head manually** to
   represent completed cleanup. A subsequent deregistration clears the pending refund,
   emits `Balances.Unreserved` and moves all 32,458,260,000,000 synthetic plancks from the
   manager's reserved to free balance.

## Scope

Each case calls `Core_initialize_block` at the same child height with a synthetic header.
Only selected registration, account, head and queue state carries between cases. The
harness seeds a scheduler entry with a manager dispatch origin for registrar calls, or
Root for `Paras.force_note_new_head`. It supplies the upward message directly to the
queue. The relay Wasm performs dispatch, origin checks, XCM execution and storage writes.
The [parachain runtime test](../../../templates/parachain/runtime/src/tests.rs)
separately checks the block-2 message against the public reference vector for ID 2034.

The replay skips registration, PVF validation, coretime scheduling, candidate inclusion,
network delivery, transaction validation, block finalization and session rotation. It
cannot guarantee a future fee, unlock or refund. Continue with the
[live checks](../check-unlock.md) for the intended ID, release and final on-chain state.

[release]: https://github.com/polkadot-fellows/runtimes/releases/tag/v2.7.2
[queue]: https://github.com/polkadot-fellows/runtimes/blob/v2.7.2/relay/polkadot/src/lib.rs#L1248-L1290
[hook]: https://github.com/paritytech/polkadot-sdk/blob/b71d4edae336060ead10664d4e6bc8d78ddc1924/polkadot/runtime/common/src/paras_registrar/mod.rs#L912-L925
[refund]: https://github.com/paritytech/polkadot-sdk/blob/b71d4edae336060ead10664d4e6bc8d78ddc1924/polkadot/runtime/common/src/paras_registrar/mod.rs#L316-L338
