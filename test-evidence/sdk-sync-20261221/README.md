# e-NOMT local parachain evidence · 21 December 2026

Two stock Polkadot validators finalized the local chain containing the signed transfer in
**parachain block 6**. The e-NOMT collator and a separate follower agreed on the result.
The [transfer record](network/network-result.json) includes the header path, the state
root and checks for replays, wrong signatures, missing keys and altered values.

## Check the claim offline

Start in the SDK root with the [matching database checkout](../../ENOMT_INTEGRATION.md#get-the-matching-repositories).
The first command builds only the read-only proof tools. The second command needs no network,
node, wallet or signing key. Use Linux, Python 3.10+ and the Rust toolchain below.

```sh
cargo build --locked -p enomt-proof-tools
E=test-evidence/sdk-sync-20261221
BIN="${CARGO_TARGET_DIR:-$PWD/target}/debug"
python3 -B "$E/replay.py" --bin-dir "$BIN"
```

1. [The faucet](faucet.json) issued **1 UNIT**, rejected a duplicate claim and a new account
   sent **0.1 UNIT** to a second disposable address through the restricted HTTP gateway.
2. [The proof bundle](community/result.json) pins the recipient to **5CJqu6eibmyxKwrmG296ZC7DtQ8JY99euUGvMNTvAK71MD9T**.
   The reader checks the hash of local relay header **198**, verifies standard trie
   proofs for `Paras.Heads(1000)` and `Paras.CurrentCodeHash(1000)`, then hashes the matching
   parachain header **86**. Its state root is
   `0x19b40642dc7cfbd67834725c1515beffd1b9f3376930fb0cfd4e45a6c2b05f46`.
3. The independent reader verifies 100,000,000,000 base units and a random missing key using
   the same [e-NOMT witness](community/witness.json). It rejects the wrong root and value.
   For a public check supply a relay hash from your own finalized chain. This replay assumes
   a fixed local anchor and does not validate GRANDPA signatures. Hashes authenticate the
   data under that anchor. They cannot identify the physical disk software on a remote host.

For a stronger test, run the actual parachain validation Wasm. The unoptimized executor
can take many minutes to run all cases. The tool rechecks the registered code digest,
replays a real exported proof of validity and checks the exact rejection cases.

```sh
cargo build --locked -p enomt-pvf-check
python3 -B "$E/replay.py" --bin-dir "$BIN" --pvf
```

[Candidate 2](pvf-inputs/binding.json) came from finalized ancestry. Its validation code hash
`0x2f9b25a074da7b6c78af8f32566bb6666da7870b88f3d3c3fe0f25cde3421e83` matches the code proven in the later relay header.
The [Wasm replay](pvf-result.json) checks the original, returned header and canonical
reconstruction. All twelve mutations must reach the expected Wasm trap. The cases include
substitution of an ordinary trie proof, false absence, a forged value, an unsupported
witness version, wrong roots, a truncated witness and invalid Aura seals. Timeouts and
compilation errors fail the run. The replay covers this single-block V2 candidate format.

## Sources and tests

| Check | Evidence |
| --- | --- |
| SDK code [961b3530ff99](https://github.com/PolkadotDom/polkadot-sdk/commit/961b3530ff998146c84ebe14e02ae6e2474d1ed2) and e-NOMT [be7e9ce](https://github.com/PolkadotDom/enomt/commit/be7e9cec196cfab378f7993ec453d1f872faad09) | [Before](build-before.json) and [after](build-after.json) include clean trees, binary digests and Cargo.lock |
| [e-NOMT upgrade tests](https://github.com/PolkadotDom/enomt/tree/0583b74af6fd04abfeab9d6ba830c81519ad97f0/test-evidence/estimation-20261221) | 341 passed, one previously ignored stress test. Bidirectional September reopen and rollback plus matching witness bytes |
| [14 Rust test groups](focused/result.json) | 548 passed. [Runtime](focused/demo-runtime.log), [database](focused/client-db.log), [RPC](focused/rpc-proof.log) and [state machine](focused/state-backend.log) are included |
| Operational checks | [98 Python](checks/tool-tests), [4 browser-side](checks/web-tests) and [6 genesis](checks/genesis) tests |
| [Standalone](solo/result.json) and [import replay](replay/result.json) | 30 and 10 checks, including bad-root rejection followed by a successful reimport |
| [Local Zombienet qualification](qualification-result.json) | Two [stock validators](process-before.json), collator and follower. Includes [clean](checks/restart-clean.json) and [abrupt](checks/restart-kill.json) restarts and [shutdown](stop-result.json) |

The local network used [stable2611](https://github.com/paritytech/polkadot-sdk/releases/tag/polkadot-stable2611)
and Zombienet 1.3.138 on Linux x86-64 under WSL. The SDK was built in the unoptimized
development profile. The build and test commands used a fresh Linux source checkout,
an external target directory and Rust 1.100.1 with rust-src and Wasm targets installed.

```sh
export CARGO_TARGET_DIR="$HOME/.cache/enomt-sdk/target" WASM_BUILD_WORKSPACE_HINT="$PWD"
export CARGO_PROFILE_DEV_DEBUG=0 CARGO_PROFILE_TEST_DEBUG=0 CARGO_INCREMENTAL=0
export RUSTUP_TOOLCHAIN=1.100.1 CARGO_BUILD_JOBS=5 RUST_TEST_THREADS=2 CC=clang CXX=clang++
unset SKIP_WASM_BUILD
cargo build --locked --keep-going -p parachain-template-node -p enomt-pvf-check \
  -p solochain-template-node -p enomt-proof-tools
python3 -B scripts/enomt-parachain/test-focused.py --extended --jobs 5 \
  --target "$CARGO_TARGET_DIR" --out "$(mktemp -d)/focused"
```

Follow the [local setup](../../scripts/enomt-parachain/README.md) to install the
binaries in a separate directory and rerun qualification with fresh data. The logs
refer to temporary paths on the test machine. The bundle omits build caches, verbose
Cargo JSON streams, node directories and private keys. SHA256SUMS covers the retained
evidence. It detects changes relative to this checkout and is not a signature.

## Limits and public launch

Earlier runs finalized blocks but timed out on a transfer. Profiling exposed repeated
reads of large neighboring values during witness estimation. After the database fix,
shared estimates across runtime calls and a value-hash-checked Wasm cache, block 6 took
232 ms to propose with a two-second budget. This is one debug observation under changing
load. It is unsuitable for throughput comparisons.

The local network ran a development genesis, known keys and an unmodified local relay.
[Public genesis checks](checks/genesis) used fixtures. One [genesis export](checks/genesis) logged a transaction-pool shutdown during the short-lived
command. The process exited successfully, plain and raw exports matched and the
[repeat](checks/genesis-repeat) passed all six cases without that diagnostic.
The [Polkadot quote](preflight/quote.json)
used a 98-byte exported head and 2,778,246-byte validation code with dummy keys and ID.
A [second quote](preflight/quote-later.json) at 15:42 UTC reported 32 full regions
available at about 893.875 DOT each plus a 3,245.826 DOT registration reserve.
The model's 100 DOT cap is illustrative. Prices and inventory change before execution.
The [unlock dry run](preflight/unlock.json) used a reference parachain.
The [manager rehearsal](../../scripts/enomt-parachain/manager-rehearsal/README.md) used
real relay Wasm with synthetic messages and session notifications. No mainnet ID,
region, transaction, fee, unlock or refund was obtained. Read the
[launch plan](../../scripts/enomt-parachain/PUBLIC-LAUNCH.md) and
[runtime limits](../../templates/parachain/runtime/README.md) before taking financial risk.
