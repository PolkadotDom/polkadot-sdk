# e-NOMT demonstration runtime

Users can submit signed balance transfers and system remarks. The local token uses
12 decimals and an existential deposit of 0.001 tokens. The chain charges fees.
Neither Sudo nor a general upgrade or key rotation mechanism is available.

**Never send cross-chain assets here.** Starting with spec version 2, the runtime
checks relay message queue commitments and acknowledges inbound DMP and HRMP
messages while discarding their payloads. There is no XCM execution or recovery.
The 256 KiB block limit includes mandatory inherents, so a sufficiently large
relay proof or inbound batch can still stall block production.

The only optional outbound application message is a one-time Polkadot
`Registrar.remove_lock` request for this parachain's own ID. The genesis setting
`managerUnlock.enabled` defaults to false. If explicitly enabled, block 2
uses the current relay host configuration to queue a fixed XCM v5 message
with at most 0.01 DOT from the parachain's relay sovereign account. Unused
funds are directed back to that account. The runtime consumes the flag even
if queuing fails. The relay may process a queued message in a later block.
Recheck the Polkadot call indices and dry-run the actual bytes and origin
before registration. Confirm the resulting manager lock on the relay chain.
An enqueue event alone cannot establish successful execution. Never enable
this option on another network.

The development and local presets fund publicly known keys and use Alice for
Aura. Keep them on loopback. For a fresh public test deployment, replace the
account list, fixed Aura authorities and parachain ID before exporting genesis.
See the [parachain harness](../../../scripts/enomt-parachain/README.md).

Run the native runtime tests from the SDK root.

```sh
SKIP_WASM_BUILD=1 cargo test --locked -p parachain-template-runtime --lib
```

The tests construct a relay storage proof, dispatch the inherent, and check the
DMP count and HRMP watermark. They also check that a changed downward payload
or omitted horizontal message invalidates the block. Separate three-block
fixtures check the default, fixed outgoing bytes and queue failure with no
retry. Use a full Wasm build and live relay validation to test parachain execution.
