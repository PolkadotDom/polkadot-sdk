# Included runtime storage boundary review

Reviewed the working tree on 2026-09-10. This is a bounded source review of the default `enomt-solo-sdk/templates/solochain` runtime and its unprivileged extrinsics, transaction extensions, and normal block hooks. It is not a general runtime audit or a claim that arbitrary Substrate runtimes are safe on this backend. No additional execution tests were run for this review; integration results are recorded separately.

No path was found from an ordinary non-Sudo extrinsic to child storage or a caller-selected stored key outside **1..=1024 bytes**. The inspected ordinary paths use FRAME storage items whose keys are fixed in shape, with account IDs and numeric indices of fixed encoded length. This conclusion assumes the included runtime code, valid existing state, and no prior privileged authorization of a different runtime.

There is a concrete privileged exception: **the included dev/local presets give Sudo to Alice, whose development secret is public**. Sudo can call `System::set_storage` or `System::kill_storage` with an empty or oversized key and abort the host process. Therefore the development presets must not be presented as protecting an exposed chain against outsiders who can sign as Alice. Changing the Sudo account to a private account would restrict that power; it would not remove the privileged failure path.

## Concrete call reachability

| Entry point | Inputs affecting storage | Boundary finding |
| --- | --- | --- |
| `System::remark`, `remark_with_event` | Arbitrary remark bytes | Remark bytes are ignored or hashed into an event value. They are not used as raw storage keys. Events and extrinsic bookkeeping have fixed storage keys. |
| `Balances::transfer_allow_death`, `transfer_keep_alive`, `transfer_all`, `burn` | Destination/account, amount, flags | Account lookups resolve to `AccountId32`; balance and System account maps have 80-byte keys. Unsupported `MultiAddress` variants fail lookup instead of becoming raw keys. |
| `Balances::upgrade_accounts` | A vector of `AccountId32` | The number of accesses varies, but every account key remains 80 bytes. No caller-provided prefix or raw key is used. |
| `Template::do_something`, `cause_error` | `u32` value or no payload | Access one 32-byte `StorageValue` key; event/account bookkeeping remains fixed in shape. |
| `Timestamp::set` | Unsigned inherent carrying `u64` timestamp | Accesses timestamp storage values and Aura's fixed slot/authority storage. Its timing/origin checks do not introduce raw storage keys. |
| GRANDPA equivocation calls | Equivocation evidence plus `KeyOwnerProof` | This runtime sets `KeyOwnerProof = sp_core::Void`, so valid evidence calls cannot be constructed by normal SCALE decoding. `EquivocationReportSystem = ()`; no configured offence/session subsystem introduces storage paths. |
| `System::apply_authorized_upgrade` | Arbitrary proposed Wasm bytes | Publicly callable, but requires a previously root-authorized matching code hash. Writes the fixed `:code` key. A privileged authorization can replace the reviewed runtime, so subsequent execution is outside this review. |
| Sudo calls by an account other than the configured Sudo account | Nested call or account ID | `ensure_sudo` rejects before dispatching the nested call. The key check itself reads one fixed storage value. |
| Root-only System/Balances/GRANDPA calls | Some include raw storage keys, prefixes, or runtime code | Ordinary signed/unsigned origins fail `ensure_root` before those operations. Sudo can bypass that restriction by supplying Root. |

Aura and TransactionPayment expose no ordinary dispatchable storage-key selector. The configured transaction extensions check authorization, signature context, versions, genesis, era, nonce, weight, fees, and metadata. Their relevant storage access uses System account/block maps, fee storage values, or the fixed runtime-code key. The runtime contains no Contracts, child-trie pallet, utility/proxy dispatcher, scheduler, or configured custom migration. The experimental System task call is feature-gated; no task declarations were found in the included pallets.

## Key construction and hooks

The composed pallets are System, Timestamp, Aura, Grandpa, Balances, TransactionPayment, Sudo, and Template. The source search found no `ChildInfo`, child-storage API, or child-storage module invocation in their runtime source paths.

FRAME's generators document and implement the 32-byte pallet/item prefix. The relevant concrete key shapes are:

- `StorageValue` and storage-version entries: 32 bytes.
- System/Balance account maps and System event-topic maps: `32 + Blake2_128Concat(32)` = 80 bytes.
- System block-hash and extrinsic-data maps: `32 + Twox64Concat(u32)` = 44 bytes.
- GRANDPA set-to-session map: `32 + Twox64Concat(u64)` = 48 bytes.
- Direct well-known keys: `:code`, `:heappages`, `:extrinsic_index`, and `:intrablock_entropy`, all nonempty and short.

Variable-sized extrinsics, remarks, events, authority lists, and account vectors are values or collections of separately addressed fixed-length keys; their payload length does not become key length. Normal initialization/finalization and account creation/reaping use these same storage items. Configuration uses `OnNewAccount = ()`, `OnKilledAccount = ()`, no custom single/multiblock migrations, and no custom pre/post-inherent hooks. Empty **iteration prefixes/cursors** remain valid and are distinct from empty **stored keys**.

## Privileged abort path and scope limits

The concrete path is:

`Alice-signed Sudo::sudo(System::set_storage([(empty_or_1025_byte_key, value)]))`

`Sudo::ensure_sudo` succeeds under the supplied presets, then `dispatch_bypass_filter` invokes the System call as Root. `System::set_storage` calls `storage::unhashed::put_raw`, which reaches `Ext::place_storage`. That method holds the native `AbortGuard` and calls `StateBackend::hint_write`; the NOMT branch asserts the 1..=1024-byte stored-key restriction. `System::kill_storage` reaches the same boundary. This is an availability failure, not a silent acceptance of an invalid NOMT commitment. Writes with reserved child-root prefixes are separately refused by externalities; simply choosing such a prefix does not create a child trie.

Root can also install or authorize runtime code that uses child storage. The backend returns unsupported-operation errors for child reads and does not provide child-root computation; externalities expect backend calls to succeed and use `AbortGuard`. Thus unsupported host calls by a future runtime can terminate the process. Wasm execution does not by itself make these native host failures recoverable. A filter that only blocks inner System calls would also be insufficient against Sudo, which uses `dispatch_bypass_filter`.

The node currently accepts custom chain-spec files and does not attest that their runtime is exactly this reviewed runtime. New pallets, custom genesis/runtime code, runtime upgrades, experimental features, benchmarking, and administrative RPC/runtime calls require a renewed boundary review. Resource exhaustion, fee/weight calibration, malicious privileged code, and general cryptographic/consensus correctness are outside this narrow key/child-storage review.

## Replay command review

The inspection node's explicit `--node-key` is appropriate, and its `--no-prometheus`, loopback RPC/P2P binding, zero peers, and `--sync full` avoid unrelated service configuration conflicts.

`import-blocks` does **not** require an explicit node key, `--sync`, or `--no-prometheus`. `ImportBlocksCmd` flattens only `SharedParams` and `ImportParams`; its `CliConfiguration` has no `NetworkParams`, defaults to `NetworkConfiguration::new` with `SyncMode::Full`, and defaults Prometheus to disabled. The command uses `service::new_partial` and the Aura import queue; it does not start the networking service. Those inspection-node flags should not be added to the import command because the subcommand does not accept them. The existing `--chain local --database nomt --state-pruning 8 --blocks-pruning archive` matches the service guards and the JSON import format.

## Source anchors

Paths below are relative to the workspace root:

- `enomt-solo-sdk/templates/solochain/runtime/src/lib.rs`: runtime composition, account type, transaction extensions.
- `enomt-solo-sdk/templates/solochain/runtime/src/configs/mod.rs`: runtime and pallet configuration.
- `enomt-solo-sdk/templates/solochain/runtime/src/genesis_config_presets.rs`: Alice Sudo key in dev/local presets.
- `enomt-solo-sdk/substrate/frame/system/src/lib.rs`: default configuration near 400; dispatchables 713–905; storage items 984–1114.
- `enomt-solo-sdk/substrate/frame/sudo/src/lib.rs`: nested dispatch at 205–282; Sudo authentication at 353.
- `enomt-solo-sdk/substrate/frame/balances/src/lib.rs`: storage maps 503–553; dispatchables 649–873.
- `enomt-solo-sdk/substrate/frame/grandpa/src/lib.rs`: equivocation calls 200–246; storage 308–344.
- `enomt-solo-sdk/substrate/frame/support/src/storage/generator/{map,value}.rs`: storage-key construction.
- `enomt-solo-sdk/substrate/primitives/state-machine/src/state_backend.rs`: key checks 296–319; native write hint 368; root prevalidation 483 onward; unsupported child operations.
- `enomt-solo-sdk/substrate/primitives/state-machine/src/ext.rs`: AbortGuard 48; storage reads 135; write path 342; root host calls 479 onward.
- `enomt-solo-sdk/substrate/client/cli/src/{commands/import_blocks_cmd,config}.rs`, `substrate/client/network/src/config.rs`, and `templates/solochain/node/src/command.rs`: replay command configuration and import path.
