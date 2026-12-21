# Check the Polkadot manager unlock

**Never rely on the registration deposit being recoverable just because the region
expires.** The relay [locks an unset manager on the first new head][lock].
Only the matching parachain origin or relay Root can [remove that lock][remove].
After removal, subsequent heads leave the explicit `Some(false)` in place.

This demo has an [optional one-shot request][runtime]. At block 2, the parachain
asks the relay to remove its own lock. **Enabling this gives the manager authority
to replace the head, schedule upgrades, initiate a swap, relock or deregister**,
subject to relay rules. Disclose the manager and powers before bringing the chain
online. A lost or compromised manager key puts the demo and the deposit at risk.

The runtime withdraws up to **0.01 DOT** from the relay sovereign account for a
single paid XCM. It requests a refund of surplus to that same account. There is
no retry, general-purpose XCM sender or withdrawal facility. Even on success,
budget for the entire sovereign balance remaining inaccessible. Do not deposit
funds into this account beyond what the test requires.

## Read-only checks

Run from the SDK root with Python 3 and `libxxhash` on Linux or Ubuntu WSL. Each
check writes a fresh JSON file. The script never signs, submits, purchases or
sends messages. The opted-in **runtime** sends the actual request when authoring.
See [public launch](PUBLIC-LAUNCH.md) for the registration sequence.

1. **Before reserving an ID**, run the offline tests and simulate the exact XCM
   format with public reference ID 2034. This rehearsal uses the existing
   sovereign balance only inside a read-only simulation. Never fund that ID.

   ```sh
   S=scripts/enomt-parachain
   python3 -B "$S/check-unlock-test.py" -v
   python3 -B "$S/check-unlock.py" --stage rehearsal --out rehearsal.json
   ```

2. **After reserving your ID and before registering**, set `PARA_ID` from the
   finalized reservation event and `MANAGER` to the signer's public Polkadot
   SS58 address. Never supply private key material. Verify the output against
   the owner and the canonical relay sovereign account in an independent client.

   ```sh
   python3 -B "$S/check-unlock.py" --stage plan --para-id "$PARA_ID" \
     --manager "$MANAGER" --out plan.json
   ```

   The script matches `LocationToAccountApi_convert_location` for
   `(0, [Parachain(PARA_ID)])` to the relay's `para` account derivation.
   The `required_free_plancks` field is a target free balance. With no freezes
   this is 10,100,000,000 plancks, the 1 DOT existential deposit plus the fee cap.
   Compare `free_plancks` before funding. The sovereign, manager and faucet are
   three different accounts.

3. **After registration, PVF onboarding and sovereign funding**, set `OUT` to
   your reviewed public genesis directory. Leave authoring off. Check again
   immediately before starting the collator.

   ```sh
   python3 -B "$S/check-unlock.py" --stage preflight --para-id "$PARA_ID" \
     --manager "$MANAGER" --manifest "$OUT/manifest.json" --out preflight.json
   ```

   Check the manager, genesis, code, `Parathread` lifecycle, explicit genesis
   opt-in and free balance. Preflight requires an exact relay dry run with
   `ExpectTransactStatus(Success)`, expected withdrawal, fee and surplus deposit,
   plus rejection of a request targeting a different ID. Compare the exact
   message format against the [runtime test][test] for the released binary.

4. **After block 2 and upward queue processing**, check the actual finalized
   state before opening community access.

   ```sh
   python3 -B "$S/check-unlock.py" --stage confirmed --para-id "$PARA_ID" \
     --manager "$MANAGER" --manifest "$OUT/manifest.json" --out confirmed.json
   ```

   Require `confirmed_unlocked: true`, the matching manager, explicit
   `Some(false)`, a relay-committed head at height 2 or later and a successful
   simulated manager deregistration. A successful local enqueue alone proves
   none of these. If still locked, inspect the UMP queue and relay execution
   events before concluding the attempt failed. Restarting does not retry the
   message. A persistent lock can require a relay Root decision through Asset
   Hub governance. No recovery or timeline is guaranteed.

## What the checks establish

The helper pins [Polkadot runtime 2.7.2][release], its on-chain code hash and
the [native child origin conversion][origin]. It reads a recent finalized block
reported by two RPCs, compares their answers and rejects an unexpected runtime.
Supply `--relay` twice to select independent endpoints. Keep the local clock in
sync. RPC agreement still trusts those endpoints. Independently verify finality
and state with a trusted relay node. Before starting after a relay upgrade,
review the registrar call indices, storage encodings, XCM dispatch and fees,
retest the runtime and update the pins together.

Polkadot's [dry-run API rolls back every storage write][rollback]. It reports
execution and balance events and emits no registrar lock-change event. The
[offline relay Wasm replay](manager-rehearsal/README.md) separately checks
the lock changing to `Some(false)`, persistence across a later head and both
manager deregistrations. It supplies synthetic accounts, registration, heads,
dispatch origins, an upward queue entry and two buffered session notifications.
The relay Wasm clears the lifecycle and head at the scheduled session.
Only the post-launch check reads an actual
finalized `Some(false)` for your parachain. A preflight cannot guarantee
queue delivery, the absence of an intervening upgrade or the operator's ability
to sign later. The [SDK registrar tests][registrar-tests] separately exercise
locking, unlock persistence and deposit release in a mock relay runtime.

When retiring, follow [the two-stage refund process][refund]. For an unlocked
`Parathread`, the first manager deregistration queues offboarding. Wait until
the lifecycle clears, verify `Registrar.PendingRefunds`, then have the manager
call deregister again. Confirm unreservation in the manager's balance.

[runtime]: ../../templates/parachain/runtime/src/manager_unlock.rs
[test]: ../../templates/parachain/runtime/src/tests.rs
[registrar-tests]: ../../polkadot/runtime/common/src/paras_registrar/tests.rs
[release]: https://github.com/polkadot-fellows/runtimes/releases/tag/v2.7.2
[origin]: https://github.com/polkadot-fellows/runtimes/blob/v2.7.2/relay/polkadot/src/xcm_config.rs#L103-L116
[lock]: https://github.com/paritytech/polkadot-sdk/blob/b71d4edae336060ead10664d4e6bc8d78ddc1924/polkadot/runtime/common/src/paras_registrar/mod.rs#L912-L925
[remove]: https://github.com/paritytech/polkadot-sdk/blob/b71d4edae336060ead10664d4e6bc8d78ddc1924/polkadot/runtime/common/src/paras_registrar/mod.rs#L401-L411
[refund]: https://github.com/paritytech/polkadot-sdk/blob/b71d4edae336060ead10664d4e6bc8d78ddc1924/polkadot/runtime/common/src/paras_registrar/mod.rs#L316-L338
[rollback]: https://github.com/paritytech/polkadot-sdk/blob/b71d4edae336060ead10664d4e6bc8d78ddc1924/polkadot/xcm/pallet-xcm/src/lib.rs#L3137-L3195
