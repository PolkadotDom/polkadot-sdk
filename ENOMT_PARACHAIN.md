> Historical implementation guide. For the consolidated branch, supported layout, and current verification, see [ENOMT_INTEGRATION.md](ENOMT_INTEGRATION.md). Paths and separate-branch statements below describe the original qualification.

# e-NOMT parachain

**December update.** The historical description below predates the
[version 2 runtime](templates/parachain/runtime/README.md), which authenticates and
discards incoming messages. For the current chain use the [network tests](scripts/enomt-parachain/README.md)
and [Polkadot operator guide](scripts/enomt-parachain/PUBLIC-LAUNCH.md).

This checkout runs an e-NOMT parachain on an unmodified stock Polkadot relay
chain. On 2026-09-11, the four-node WSL/Zombienet network `qualified-02` passed
relay-finalized signed transfers, independent follower agreement, authenticated
state proofs, and adversarial replay of its registered validation Wasm. Both
relay validators enforce Secure Validator Mode.

The implementation lives in sibling checkouts `enomt-para-sdk` and
`enomt-para-db`, both on branch `enomt-parachain`. The original SDK and the
previous standalone chain remain separate. This is a working local development
network with the deliberately restricted runtime described below.

## Architecture and supported runtime

The relay chain retains its standard trie database, validation protocol and PVF
host functions. The parachain's approved validation Wasm authenticates e-NOMT
parent-state proofs, executes the block, and checks its resulting state root.
Parachain state uses e-NOMT; block metadata uses ParityDB. Header hashing remains
Blake2, while the e-NOMT state commitment uses Blake3.

The runtime supports signed balance transfers and remarks, with fixed genesis
Aura authorities. It retains the normal parachain validation-data and consensus
checks. It has no Sudo, arbitrary runtime upgrades, session rotation, XCM, child
storage, indexed event topics, or nonempty prefix operations. Incoming DMP and
HRMP messages are rejected. This is a fresh, deliberately restricted chain;
existing trie-state migration is outside this implementation.

Proof version 1 authenticates keyed values and explicit absence against the
parent root. Missing required values, out-of-scope accesses, invalid commitments,
unsupported range operations and child operations fail validation. Shared bounds
limit proof size, entry count, allocation and verifier recursion. See
[the proof protocol](docs/enomt/parachain-proof-protocol.md).
Clients must use an e-NOMT verifier for state read proofs. Nodes use full sync.

The runtime proof-size host function returns a conservative constant; storage
weight reclamation is disabled. Collator packing tracks a separate proof estimate,
and the actual encoded proof and relay PoV limits remain enforced. Database and
runtime weights need benchmarking before production deployment. Local integration
and adversarial tests do not constitute an independent security audit.

## Reproduce in WSL

Prerequisites: Rust with the Wasm target and rust-src, a C/C++ toolchain, clang,
protoc, Python 3, and the sibling `enomt-para-db` checkout. This machine uses
Ubuntu under WSL and Rust 1.98. Keep this checkout separate from the standalone
chain checkout and databases.

```sh
cd /mnt/c/Users/Dom/Documents/Blockchain/enomt-para-sdk
export CARGO_TARGET_DIR="$HOME/.cache/enomt-sdk/target"
python3 scripts/enomt-parachain/setup-tools.py
bash scripts/enomt-parachain/build.sh
bash scripts/enomt-parachain/launch.sh
```

The setup script verifies SHA-256 hashes of pinned official Zombienet 1.3.138 and
Polkadot binaries, including both PVF workers. Fresh installations use stable2611
and the [local harness](scripts/enomt-parachain/README.md) also accepts the
original pinned stable2512 set. The relay executable is
not built from this modified SDK. The network has two relay validators, one
e-NOMT collator, and one independent e-NOMT follower. It uses public development
keys on loopback ports 9945/9946 (relay) and 9950/9951 (parachain).

See [network operations and checks](scripts/enomt-parachain/README.md) for output
directories, verification commands and restart testing. All runs use fresh
directories under `/mnt/d/CodexBuilds/enomt-parachain/runs`; existing databases
are not deleted. Build artifacts default to the native Linux home cache at
`$HOME/.cache/enomt-sdk/target`. An explicit `ENOMT_PARA_TARGET_DIR` takes
precedence over `CARGO_TARGET_DIR`, which takes precedence over that default.
Use another native Linux filesystem for large builds if the WSL distribution
drive has limited space. The preparation preflight rejects timestamp precision
loss on incompatible Windows-mounted targets. Parachain executables are still
installed into the separate `enomt-parachain/bin` directory.

Both parachain nodes use the local relay validator's RPC endpoint for relay-chain
context. The follower independently executes parachain blocks and maintains its
own e-NOMT database; it does not independently verify relay finality as a light
client. The test compares the two actual relay validators' finalized chain and
the parachain head committed there. This deployment trusts its local relay RPC
endpoint in the same way as the SDK's normal external-relay collator mode.

## Validation evidence

The results below describe the original implementation qualification. The
upstream integration also passed fresh qualification, recorded separately in
[the upstream integration record](UPSTREAM_SYNC_2026-09-12.md), including 86
focused tests, 14 live network checks, eleven PVF rejections, and both restart modes.

The 13 focused state-backend tests passed. They cover proof format and resource
bounds, membership/absence, empty values, late reads and final write paths,
parallel witness association, and the inherited backend regressions. The log is
`D:/CodexBuilds/enomt-parachain/logs/state-tests.log`.
The stock relay-RPC proof wire-format regression also passed; its log is
`D:/CodexBuilds/enomt-parachain/logs/relay-rpc-tests.log`. Copies of both logs are
under `../research/enomt/`.
All 13 PVF backend adversarial tests also passed, including missing values,
false absence, collision entries, scoped ranges, state roots, and nested
transaction rollback. See `../research/enomt/parachain-pvf-backend-tests.log`.

The complete qualification evidence is under
`D:/CodexBuilds/enomt-parachain/runs/qualified-02`; portable result copies are in
[`../research/enomt/parachain-qualification/`](../research/enomt/parachain-qualification/).

| Check | Result |
| --- | --- |
| Focused native backend, PVF backend and relay-RPC tests | 27 passed |
| Invalid database, warp sync, archive state, pruned block-body startup | All four rejected before service startup |
| Stock worker Landlock, seccomp, namespace/root isolation, secure clone | All four probes passed |
| Actual relay process configuration | Both stock validators started in Secure Validator Mode; insecure flag absent |
| Relay backing, inclusion and finality | Signed transfer finalized at parachain block 8, relay block 30 |
| Account state and transaction authentication | Exact recipient increase, sender nonce, follower agreement; replay/spent nonce/forged signature rejected |
| Independent e-NOMT read proofs | Membership and absence accepted; forged value, wrong root and unwitnessed absence rejected |
| Real registered Wasm and exported PoV | Valid block 2 accepted, returned head matched, canonical reconstruction accepted; eight tampered cases rejected |
| Clean restart of both parachain nodes | Passed: relay finalized new block 20, beyond both pre-restart best heights |
| SIGKILL and recovery of both parachain nodes | Passed: relay finalized new block 25, beyond both pre-crash best heights |

The transfer hash is
`0xefbdbbb57e2958b7975262ee7351fdb483ac0527c13e12ec10bec1233419697b`.
Its parachain block hash is
`0x6afefa45ddae1823e3bbb4ad46c8164b44c3e4e41fd01266da8777a55fcb94b7`.
The registered Wasm SHA-256 is
`70a5496db245daff7bbe66e42747b57efb75f40a6956a9c3f99636dac983d7db`.

Recovery retained the original e-NOMT databases and checked full account bytes
(including balances and spent nonce), follower agreement, prior finalized headers,
and unchanged relay/parachain finalized hashes. State pruning was configured to
retain eight blocks throughout the run. The strict restart results are
`restart-clean-1789131708833326125/restart-result.json` and
`restart-kill-1789131779868782613/restart-result.json`. Earlier restart results in
the run used only the previously finalized height as their progress threshold;
the final qualification uses these stronger results.

The eight PVF mutations cover omitted parent values, false absence, forged raw
values, unknown proof version, a wrong parent state root with valid linkage and
Aura seal, a wrong relay storage root, a forged post-state root with a valid Aura
seal, and truncated proof encoding. Rejections were Wasm execution traps, not
timeouts or preparation failures. The offline helper uses the SDK's production
PVF preparation/execution functions through their testing facade, in process.
The live network separately exercises the stock relay's external PVF workers.

The September validation used Polkadot stable2512 (`1.21.0-1b9a876861a`), with official
prepare/execute workers; Zombienet is 1.3.138. No relay binary, host-function or
consensus-protocol update was required for this tested version. The validation
code registered for the parachain contains the e-NOMT verifier.

## Running network

The qualified network is left running with parachain ID 1000. Connect to
`ws://127.0.0.1:9950` (collator) or `ws://127.0.0.1:9951` (follower); relay RPC
ports are 9945 and 9946. The standalone chain continues on 9944.
Use the fresh process identities in
[`running-parachain.json`](../research/enomt/running-parachain.json) for inspection;
do not signal stale numeric PIDs. Databases and logs are under the qualification
run directory. After restart testing, the current parachain logs are in its
latest `restart-kill-*` directory.

To stop only this network safely from WSL:

```sh
cd /mnt/c/Users/Dom/Documents/Blockchain/enomt-para-sdk
python3 scripts/enomt-parachain/stop-network.py \
  --run /mnt/d/CodexBuilds/enomt-parachain/runs/qualified-02
```

This includes the replacement processes created during recovery testing. Merely
stopping the original Zombienet launcher does not manage those replacements.
