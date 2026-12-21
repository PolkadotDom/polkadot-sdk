# e-NOMT demo on Polkadot with bulk coretime

**This is a launch procedure. No para ID, allocation, live endpoint or refund is implied.**
The parachain issues test UNIT. DOT stays on the system chains and relay. Never transfer DOT,
other assets or cross-chain messages to this parachain. It has no asset recovery mechanism.

A launch requires an operator who controls a DOT account, two Linux hosts with independent relay
nodes, public DNS and TLS, fresh keys, a budget and an exit plan. Keep the signing device off
the servers. Use only the operator's public account ID in the read-only tools.

- [Cost and launch sequence](#cost-and-launch-sequence)
- [How to verify the demo](#how-to-verify-the-demo)
- [Renewal and exit](#renewal-and-exit)
- [Paseo rehearsal](#paseo-rehearsal)

## Cost and launch sequence

### 1. Check the budget and exit before moving DOT

Run from the SDK root on Linux with Python 3.10+ and libxxhash. The [quote tool](coretime-quote.py)
reads public chain state. Rerun it immediately before signing. Use the actual registration
files once available. The [unlock rehearsal](check-unlock.md) simulates an existing reference
parachain's message without changing relay state or signing anything.

```sh
python3 -B scripts/enomt-parachain/coretime-quote.py
python3 -B scripts/enomt-parachain/check-unlock.py --stage rehearsal --out rehearsal.json
```

Add `--max-region-dot 100` to the quote command to model a 100 DOT purchase cap,
or supply your own cap. The tool reports the earliest remaining relay block at or
below it if inventory lasts. A null block means the cap is below the floor or there
is no inventory. The cap covers only the region. No order or reservation is placed.

At 2026-12-21 12:47 UTC, Polkadot relay block 34,405,725 and Coretime block 5,756,809
reported runtime version 2007002. These numbers illustrate the calculation for that snapshot.

| Destination | Amount at that snapshot | Purpose |
| --- | ---: | --- |
| Relay manager | **3,245.826 DOT** | ID and registration reserve for a 98-byte head |
| Relay sovereign | 1.01 DOT minimum | 1 DOT account minimum and 0.01 DOT unlock fee cap |
| Coretime buyer | **About 909.53 DOT** | One full region, spent on purchase |

Allow separately for account minimums, transfers, destination execution and signing fees,
including the large registration extrinsic. Budget separately for hosting. The sovereign
balance may be unrecoverable.

The [registrar calculation][registrar] uses the base deposit plus the per-byte rate multiplied
by `maxCodeSize + rawGenesisHeadBytes`. At that anchor it used 0.001 DOT per byte and the
3,145,728-byte maximum, regardless of the smaller actual Wasm size. The 100 DOT reservation
counts toward the total. A sale ends or sells out, and an unneeded region has no guaranteed
refund. Set the maximum **purchase** price independently of the reserve. One DOT is 10¹⁰ plancks.

For a manual check, inspect `configuration.activeConfig` and the `registrar` constants on the
relay. On Coretime compare `broker.saleInfo`, `broker.status`, `broker.configuration`,
`broker.timeslicePeriod` and `parachainSystem.lastRelayChainBlockNumber`. The snapshot had
`saleStart=34395590`, `leadinLength=201600` and relay height 34,405,723 as seen by Coretime.
Sale 30 had sold 37 of 69 cores. The [price adapter][adapter] reduces the starting price
during the lead-in. The 10 DOT end price applies only if stock remains. The region covered
timeslices [433725, 438765), each 80 relay blocks, i.e. **[34,698,000, 35,101,200)**. At six
seconds per block this is about 28 days, starting about 20 days after the quote. Follow finalized
relay heights for actual scheduling.

**Manager decision.** The relay [automatically locks the manager][lock] at the first new head.
An ordinary signed manager cannot remove that lock. A halted, locked demo can strand the entire
reserve until relay Root governance intervenes. Stopping the node or letting the region expire
does not unlock it.

The opt-in genesis setting below makes the parachain request its own unlock once, at block 2.
This is a paid upward XCM `Transact` with native parachain origin calling only
`registrar.removeLock(this ID)`. It does not give the manager the parachain's sovereign keys.
**Unlocking gives the manager material powers**, including requesting deregistration, changing
the head, scheduling code changes and initiating swaps subject to relay rules. Protect that
signer, disclose these powers, monitor every use and publish its public address. The [relay
origin conversion][origin] and call encoding depend on the live runtime.

Stop before committing funds unless the operator accepts these powers, the cost ceiling and
the residual risk. Rehearse the **exact** unlock path on compatible local relay state,
including dispatch success, explicit `Some(false)` and the refund procedure.
The [local replay](manager-rehearsal/README.md) exercises Polkadot 2.7.2 Wasm with a
synthetic registration, balances, heads, origins and upward queue entry. It checks lock
removal, persistence and both deregistrations. The relay Wasm performs offboarding
when given synthetic session notifications. Live delivery from a parachain, elections
and actual session rotation remain untested. A dry run alone
cannot guarantee delivery, inclusion or successful unlocking. If the mechanism is disabled,
unverified or incompatible, keep the network local until a tested exit exists.

### 2. Build, rehearse and provision

1. Use [pinned sibling checkouts and build prerequisites](../../ENOMT_INTEGRATION.md). Record
   both commit IDs, compiler, target, flags, binary hashes and `Cargo.lock`. Run the
   [local qualification](README.md), [faucet smoke test](faucet/README.md) and the tests below.
   Test the actual intended release artifacts in isolation. The local harness uses known dev
   keys and a pinned test relay. Keep its specs, keys, databases and RPCs private.
2. Confirm the current [Fellowship runtime][release] and matching stock relay support the PVF,
   six-second BABE slots (`BabeApi_configuration.slotDuration = 6000`), V2 scheduling,
   actual PoV limits and the required registrar calls.
   Check that transfers and calls are enabled. [AHM v2][migration] changes the funding and
   registrar paths. Stop on a version, genesis, metadata or dry-run mismatch.
3. Follow the [two-host setup](hosting/README.md). Sync a stock Polkadot relay on each host
   against the mainnet genesis below. The collator holds only its own Aura and networking keys.
   The follower serves the constrained HTTPS RPC and has its own networking identity. Prepare
   its stable public TCP bootnode address, e.g. `/dns4/peer.example.org/tcp/30333/p2p/PEER_ID`.
   Prepare DNS and certificates, but keep public services closed during staging.
4. Create fresh sr25519 Aura keys privately, one per collator. Verify control of each, store
   protected backups and record only the SS58 prefix 42 public addresses. Use the
   [faucet instructions](faucet/README.md) to make an independent test-token signer. Never
   put private URIs in a shell command, genesis file, manifest or publication.

```sh
unset SKIP_WASM_BUILD
export CARGO_TARGET_DIR="$HOME/.cache/enomt-sdk/target"
export WASM_BUILD_WORKSPACE_HINT="$PWD"
python3 -B scripts/enomt/prepare-wsl.py
cargo build --locked --release -p parachain-template-node -p enomt-pvf-check -p enomt-proof-tools
BIN="$CARGO_TARGET_DIR/release"
cargo test --locked -p enomt-proof-tools --bin enomt-relay-proof
python3 -B scripts/enomt-parachain/test-public-verification.py
ENOMT_PARA_NODE="$BIN/parachain-template-node" \
  python3 -B scripts/enomt-parachain/public-genesis-test.py -v
```

### 3. Fund the manager and reserve an ID

Check the DOT account's spendable balance on **each** chain. Asset Hub (para 1000), the relay
and Polkadot Coretime (para 1005) have separate balances. Verify chain identities through an
independent trusted node or wallet before signing anything.

| Chain | Genesis hash |
| --- | --- |
| Polkadot relay | `0x91b171bb158e2d3848fa23a9f1c25182fb8e20313b2c1eb49219da7a70ce90c3` |
| Polkadot Coretime | `0xefb56e30d9b4a24099f88820987d0f45fb645992416535d87650d98e00f46fc4` |

If funds are on Asset Hub, use the wallet's [teleport flow][teleport] to the **Polkadot relay**
manager account. Check the source, destination, raw AccountId32, amount and all fees on the
signer. Leave sufficient funds above both minimum balances after fees. Verify a small transfer
above the destination minimum first. Confirm success and credited balance on the destination
before sending more. A successful source extrinsic alone is insufficient. Use a separate
teleport to Coretime for the region later. Do not resend an unresolved transfer.

On the relay, submit `registrar.reserve()` from the intended manager. Wait for finality,
`system.ExtrinsicSuccess` and `registrar.Reserved`. Take `PARA_ID` from the event, confirm
`registrar.paras(PARA_ID).manager` and reserved balance. `nextFreeParaId` is only a preview.
Use a metadata-aware signer with support for the large registration call. Check fees and
simulate each transaction before signing. Save finalized hashes and event indices.

### 4. Bind keys, genesis and the recovery plan

Set `MANAGER` to the manager's public Polkadot SS58 address. Set `AURA_SS58`, `FAUCET_SS58` and
`PARA_BOOT_MULTIADDR` to the public values from the two hosts. Use a fresh `OUT` directory.
The following example explicitly opts in to the powers and fee in step 1.

```sh
S=scripts/enomt-parachain
python3 -B "$S/check-unlock.py" --para-id "$PARA_ID" --manager "$MANAGER" \
  --stage plan --out unlock-plan.json
python3 -B "$S/public-genesis.py" --node "$BIN/parachain-template-node" \
  --relay-chain polkadot --para-id "$PARA_ID" --aura "$AURA_SS58" \
  --faucet "$FAUCET_SS58" --bootnode "$PARA_BOOT_MULTIADDR" \
  --enable-manager-unlock-accept-privileges-and-0-01-dot-fee --out "$OUT"
python3 -B "$S/coretime-quote.py" --head "$OUT/genesis-head.hex" \
  --code "$OUT/validation-code.hex"
```

Inspect `manifest.json` and `spec.json`. Confirm `enomt-polkadot-$PARA_ID`, live chain type,
all authorities against their inspected public keys, the bootnode, `managerUnlockEnabled`
and exactly one funded genesis account, the faucet, holding 1,000,000 UNIT. Repeat `--aura`
for additional fixed authorities if planned. Fresh authorities cannot be rotated by a session
pallet. A lost sole key can stop the chain.

Verify exported Wasm and genesis head fit `maxCodeSize` and `maxHeadDataSize` and the full signed
call fits relay block length, weight and RPC limits. For reference, the sampled relay allowed
3,145,728 bytes of code and a 20,480-byte head. If oversized, rebuild appropriately and regenerate
the entire bundle. Never replace the Wasm independently after exporting the head. Use the
e-NOMT node's genesis export, which computes the e-NOMT state root.

### 5. Register and stage without authoring

Submit `registrar.register(PARA_ID, genesisHead, validationCode)` from the same manager with
the two **decoded hex payloads** from `genesis-head.hex` and `validation-code.hex`. In a hex
field use the `0x` string directly. A binary file input needs decoded bytes. Avoid wrapping
the payloads in a second SCALE length. Verify finality and `registrar.Registered`, then wait
for PVF approval and lifecycle transition. Confirm the relay's `paras.heads` and
`paras.currentCodeHash` match the export and `manifest.validationCodeHash`. Check
`paras.paraLifecycles` for `Parathread`, the expected on-demand lifecycle even when using a
bulk task assignment. A registration event alone is insufficient.

Follow [the unlock checks](check-unlock.md). Derive the relay sovereign using the runtime
location converter for this exact parachain and independently match the plan. From the relay
fund it using `balances.transferKeepAlive` after confirming the public destination and
minimum. The sovereign is distinct from the manager, faucet and sibling sovereign on Coretime.
Only fund the intended minimum plus fee budget. Residual DOT may remain there.

```sh
python3 -B "$S/check-unlock.py" --para-id "$PARA_ID" --manager "$MANAGER" \
  --stage preflight --manifest "$OUT/manifest.json" --out unlock-preflight.json
```

Install `raw.json` unchanged on both hosts. Insert the Aura key interactively into the
collator's exact chain and base path as its service user, following [hosting](hosting/README.md).
Start the follower. Keep authoring off until the sovereign is funded, lock state, manager,
chain identities and dry run are correct, and the release and rollback checks pass. Anyone
can order blockspace for a registered parachain. A region start date is no safety barrier.

### 6. Purchase and assign one bulk region

Recheck the live quote, region start/end, sale phase and cores remaining. Waiting for a lower
price risks a sellout. Verify Coretime receipt of the chosen budget from Asset Hub, allowing
for its existential deposit and fees. Keep the account signing key off the node hosts.

1. On **Polkadot Coretime**, call `broker.purchase(priceLimit)` only while public sales are
   open, stock remains and the price is within budget. Use an integer planck ceiling.
   Wait for finality and `broker.Purchased`. Record the actual price, duration and complete
   `regionId` (begin, core, mask). Check `broker.regions(regionId)` for the intended owner.
2. To use a shorter **existing** region, confirm ownership, exact time span, mask, uncommitted
   future slices and any prior schedule. An owner can transfer an available region via
   `broker.transfer`. `broker.partition(regionId, pivot)` uses an offset in timeslices, strictly
   between zero and duration. Verify both resulting IDs and end times. Partitioning clears
   the paid field, losing ordinary renewal eligibility. It does not reduce a completed
   purchase price. [This runtime filters interlacing][filter] even though the call is visible.
3. Assign to task **PARA_ID**, never the core number. For continuous service, check the full,
   unmodified region and task twice, then call `broker.assign(regionId, PARA_ID, Final)`
   before its first timeslice is committed. `Final` removes the region from the owner's
   control. `Provisional` allows changes to future uncommitted capacity, with a subsequent
   full final assignment needed for renewal. Confirm `broker.Assigned`, the actual duration
   and task in the workplan, and `broker.Renewable` plus a complete potential renewal if
   eligible. Check for a dropped region. A late assignment can lose some or all of its time.
4. Watch `broker.status.lastCommittedTimeslice` and the relay schedule. Check stock,
   expected lead time and finality on both chains. Scheduling starts at the allocated
   region boundary. Do not assume immediate inclusion. See [purchase and assignment][purchase],
   [broker implementation][broker] and [renewals][renewal].

### 7. Start, confirm the unlock and open access

Repeat `preflight` against fresh finalized state immediately before authoring. Start the
collator with the [service templates](hosting/README.md) when ready. Both parachain nodes
require `--database nomt --sync full --state-pruning 256 --blocks-pruning archive`.
Use the stock relay's normal trie. Keep collator, raw follower, relay and metrics RPCs private.
Confirm correct relay genesis, full sync, peers, Aura slot production and relay inclusion.
At a finalized parachain height of at least two, wait for relay processing, then run

```sh
python3 -B "$S/check-unlock.py" --para-id "$PARA_ID" --manager "$MANAGER" \
  --stage confirmed --manifest "$OUT/manifest.json" --out unlock-confirmed.json
```

Require finalized `registrar.paras(PARA_ID).locked = Some(false)`, the expected manager
and a successful read-only deregistration simulation.
An unset value or success in the collator log is insufficient. If the request fails, stop
rollout and further spending, preserve evidence and investigate while the parathread has
capacity. There is no automatic retry. A locked manager may need relay Root governance.

Use the verification command below against the private follower (`http://127.0.0.1:9951`)
and the faucet account before opening the [HTTPS gateway](hosting/README.md) and
[faucet](faucet/README.md). From outside the hosts test TLS, the RPC allowlist, rate limits
and an actual faucet receipt through finality. Check a fresh account proof and confirm a new
signed transfer. Verify that collator/admin ports and signing material are inaccessible.
Only then announce a network.

## How to verify the demo

Publish a signed release manifest with the SDK and e-NOMT commits, reproducible build settings,
binary digests, raw spec, registration files, relay and parachain genesis hashes, para ID,
validation code hash, manager and its powers, finalized evidence, allocation dates and the actual
RPC and faucet URLs. Share only public data. A community member can run an independent follower
from genesis using the raw spec and their own stock relay node.

For a read-only check, start with the [pinned sibling repositories](../../ENOMT_INTEGRATION.md#get-the-matching-repositories).
This small build includes the standard relay trie reader and e-NOMT core verifier.
It needs neither a collator nor a signing key. Run from the SDK root.

```sh
cargo build --locked -p enomt-proof-tools
BIN="${CARGO_TARGET_DIR:-$PWD/target}/debug"
```

1. Use a fresh test-only account, formatted as SS58 prefix 42. Request **1 UNIT** with its
   public address. Never provide a seed. A returned transaction hash means submission.
   Wait for relay finality before verifying the account. UNIT has 12 decimals, with a
   0.001 UNIT minimum balance. Try a small `balances.transferKeepAlive` or `system.remark`
   using runtime metadata and a local test signer. Check the finalized recipient balance
   and sender nonce. For a reproducible [community trial](faucet/README.md#try-a-transfer),
   use the disposable local wallet tool to claim and send 0.1 UNIT. Use the resulting second
   address as `TEST_SS58` and its receipt height as `MIN_HEIGHT` below. No DOT or bridge is needed.
2. Use the [two-host guide](hosting/README.md) for supported JSON-RPC calls. The public
   interface uses individual HTTPS POST requests. Clients requiring subscriptions or
   unrestricted RPC can use a private follower. A basic check is

   ```sh
   curl -fsS "$RPC" -H 'Content-Type: application/json' \
     -d '{"jsonrpc":"2.0","id":1,"method":"chain_getFinalizedHead","params":[]}'
   ```

3. Independently build the verification tools from the published commits. Check the published
   `validationCodeHash` by rebuilding the same Wasm and hashing its exact registered bytes
   with Blake2b-256. Source `PARA_ID`, `GENESIS_HASH` and `CODE_HASH` from this reviewed
   manifest, independently of the RPC. Pin a recent finalized Polkadot relay block hash from
   a trusted light client or your own fully verified relay node as `ANCHOR`.

   ```sh
   python3 -B scripts/enomt-parachain/verify-public.py \
     --bin-dir "$BIN" --rpc "$RPC" --account "$TEST_SS58" \
     --para-id "$PARA_ID" --genesis "$GENESIS_HASH" --code-hash "$CODE_HASH" \
     --anchor "$ANCHOR" --min-height "$MIN_HEIGHT" --out "$NEW_EVIDENCE_DIRECTORY"
   ```

The [verifier](verify-public.py) independently re-encodes the relay header and checks its
hash. Two default relay endpoints, `https://rpc.polkadot.io` and
`https://polkadot-rpc.n.dwellir.com`, must agree on the finalized block. Override them with
two `--relay` arguments. Without `--anchor`, finality rests on their reports. This script
does not validate GRANDPA signatures. Use a recent anchor within retained state.

The [relay verifier][relay-tool] checks ordinary trie nodes against that header's state root
for `Paras.Heads(PARA_ID)` and `Paras.CurrentCodeHash(PARA_ID)`. It checks the latter against
the pinned validation code. The former must equal the full encoded parachain header. The
script extracts the parachain state root and asks for account membership plus absence of a
new random key at this exact block. The [e-NOMT verifier][nomt-tool] checks the actual paths
and Blake3 value commitments against that root, then must reject a modified root and a false
account value. A conventional Substrate trie witness cannot satisfy these checks. A node name,
database setting or `Nomt` JSON label alone cannot establish them either.

Keep `result.json`, `relay-header.json`, `para-header.json`, `relay-proof.txt` and
`witness.json` together. For a second live check use a new directory, a newer anchor and
`--min-height` set above the previous `para_height`.

### Replay saved proofs without a running chain

Set `DIR` to the saved evidence directory, e.g. the local qualification's `community/`.
Use the original relay hash from an independent trusted source as `ANCHOR` and the reviewed
code and chain pins. For local evidence use ID 1000 and the local relay and parachain
genesis hashes. This command needs no network and writes no files.

```sh
python3 -B scripts/enomt-parachain/verify-public.py \
  --offline "$DIR" --bin-dir "$BIN" --anchor "$ANCHOR" --code-hash "$CODE_HASH" \
  --relay-genesis "$RELAY_GENESIS" --para-id "$PARA_ID" --genesis "$GENESIS_HASH" \
  --account "$TEST_SS58" --min-height "$MIN_HEIGHT"
```

Omit `--account` to verify the recorded recipient. Replay recomputes both header hashes,
checks the relay proof, repeats both e-NOMT checks and negative controls, and checks the
saved result. Offline genesis hashes are checked against the record only. The two headers
cannot prove ancestry to genesis. Copying every pin from the bundle checks its internal
consistency without independently establishing finality or origin.

The underlying proof checks can also be run separately using the verified root, account
key and value, absence key and relay root from the result.

```sh
"$BIN/enomt-para-proof" "$STATE_ROOT" "$ACCOUNT_KEY" "$ACCOUNT_VALUE" "$DIR/witness.json"
"$BIN/enomt-para-proof" "$STATE_ROOT" "$ABSENCE_KEY" absent "$DIR/witness.json"
"$BIN/enomt-relay-proof" "$PARA_ID" "$RELAY_STATE_ROOT" "$CODE_HASH" < "$DIR/relay-proof.txt"
```

This demonstrates e-NOMT-compatible authenticated state and checks the current registered code
at a chosen relay block. It cannot identify a remote host's physical database, attest its
executable, authenticate the entire prior code history or prove that every collator behaves
the same. An unlocked manager can replace the head. A state proof alone cannot establish
which state transitions led to it. For stronger evidence, keep the source pins, monitor
relay registrar calls, sync an independent follower, and
publish candidate PoV, matching historical validation code and persisted validation data
for independent PVF replay. The [local replay harness](README.md) uses local IDs, keys and
ports. Its mutation checks are separate from this public read-only verifier.

## Renewal and exit

Monitor relay inclusion gaps, peer counts, CPU, disk growth, proof sizes, faucet inventory,
RPC errors, TLS expiry and registrar lock state. Archive block bodies grow even when old state
is pruned. Fixed authorities have no session rotation. Mandatory inherents count toward the
256 KiB block cap. Large message batches could still impair production. The runtime consumes
and discards inbound DMP/HRMP payloads and has no general-purpose XCM or asset handling.

- For renewal, check the complete `broker.potentialRenewals` record for the expiring core
  and start of the next region. Verify the price, funding and schedule during the next
  interlude before open sales. `broker.renew(core)` spends the recorded price without a
  user-supplied price ceiling. Verify `Renewed` and the **new** core ID and expiry. Do not
  assume automatic renewal. A partitioned or late assignment may require a fresh purchase.
- To retire, disable new claims, announce the cutoff, let pending transactions finalize and
  preserve public evidence. Confirm the actual lifecycle and manager privileges before
  shutting down authoring. A bulk assignment is distinct from a historical parachain lease.
  Check existing assignments and stop future renewals separately.
- If only an ID was reserved and lifecycle is absent, the manager can use
  `registrar.deregister(id)` to release that reserve. For an unlocked `Parathread`, the first
  call schedules offboarding. Wait for lifecycle to clear and verify `registrar.pendingRefunds`.
  The manager calls `registrar.deregister(id)` **again** to claim it. Confirm the pending
  entry disappears and reserved balance actually falls. See the [refund logic][refund].
- If locked, the first request requires the parachain or relay Root to unlock or deregister.
  This deployment has only the one-shot request. Relay governance approval is uncertain.
  Deposit, sovereign balance, coretime purchase and fees are separate. Never promise a full
  refund.

## Paseo rehearsal

Use an independent spec, keys and ID with `--relay-chain paseo` and omit manager unlock.
The [current relay spec][paseo-spec] has ID `paseo`, protocol `pad` and genesis
`0x374057be67b355151f271ff70c3db98308c62c8adc48dc6724b6a009a1a014fd`. Use that spec
explicitly for both stock nodes and the relay side of both parachain nodes. The bundled
hosting preflight pins Polkadot. Use a separate manually configured test setup. Request
a capacity share and agree on registration and offboarding with [Paseo support][support]
first. The [operators retired the Paseo Coretime chain][paseo] and now assign shared cores
on the relay. Do not assume a public sale or working on-demand pool. Obtain test PAS only
if the agreed registration process requires it. A successful rehearsal here cannot exercise
the Polkadot-specific manager unlock.

Pass the above `--relay-genesis` and both `--relay https://paseo-v2.rpc.turboflakes.io`
and `--relay https://rpc-paseo.stakeworld.io` to the verifier. For local qualification use
the generated relay genesis, loopback relay HTTP ports 9945 and 9946, parachain port 9951,
ID 1000, the actual local code and genesis hashes, and a funded local account. The real
Asset Hub test fixtures in the Rust relay verifier test only the relay trie layer.

[release]: https://github.com/polkadot-fellows/runtimes/releases/tag/v2.7.2
[registrar]: https://github.com/paritytech/polkadot-sdk/blob/b71d4edae336060ead10664d4e6bc8d78ddc1924/polkadot/runtime/common/src/paras_registrar/mod.rs
[lock]: https://github.com/paritytech/polkadot-sdk/blob/b71d4edae336060ead10664d4e6bc8d78ddc1924/polkadot/runtime/common/src/paras_registrar/mod.rs#L913-L921
[refund]: https://github.com/paritytech/polkadot-sdk/blob/b71d4edae336060ead10664d4e6bc8d78ddc1924/polkadot/runtime/common/src/paras_registrar/mod.rs#L316-L338
[origin]: https://github.com/polkadot-fellows/runtimes/blob/v2.7.2/relay/polkadot/src/xcm_config.rs#L103-L116
[adapter]: https://github.com/paritytech/polkadot-sdk/blob/0ef46015315b7fb3579422d3ce0f20951dc36d7d/substrate/frame/broker/src/adapt_price.rs
[broker]: https://github.com/paritytech/polkadot-sdk/blob/0ef46015315b7fb3579422d3ce0f20951dc36d7d/substrate/frame/broker/src/dispatchable_impls.rs
[filter]: https://github.com/polkadot-fellows/runtimes/blob/v2.7.2/system-parachains/coretime/coretime-polkadot/src/lib.rs#L203-L215
[teleport]: https://developers.polkadot.com/wiki/learn/how-to/teleport-dot-ksm/
[migration]: https://forum.polkadot.network/t/polkadot-technical-fellowship-opendev-call-proceedings-20-october-2026/19084
[purchase]: https://developers.polkadot.com/parachains/launch-a-parachain/obtain-coretime/
[renewal]: https://developers.polkadot.com/parachains/runtime-maintenance/coretime-renewal/
[relay-tool]: ../../tools/enomt-proof-tools/src/main.rs
[nomt-tool]: ../../templates/solochain/node/src/bin/enomt-solo-proof.rs
[paseo-spec]: https://github.com/paseo-network/paseo-chain-specs
[paseo]: https://forum.polkadot.network/t/testnet-q3-2026-the-polkadot-testnet-on-a-new-relay-chain-at-half-the-footprint/19188
[support]: https://github.com/paseo-network/support
