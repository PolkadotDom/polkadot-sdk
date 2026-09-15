> Historical implementation guide. For the consolidated branch, supported layout, and current verification, see [ENOMT_INTEGRATION.md](ENOMT_INTEGRATION.md). Paths and separate-branch statements below describe the original qualification.

# e-NOMT standalone chain

This isolated SDK checkout starts from `nomt_poc` commit
`88576beede70c0542bf50c8ec0844d8f6ac14613`, with fixes developed for a
native e-NOMT Aura/GRANDPA solochain. The sibling `../enomt-solo-db`
checkout is based on `e3ef76e63cb416bc6215767f3f797b721456405f`.
Both completed standalone checkouts use branch `enomt-secure-solo`. The matching
database hardening commit is `d62b9677894140149a2334b7e31bb6613b729bbd`.
Keep that sibling checkout when building; Cargo resolves the local database path.

The standalone node builds and runs on Ubuntu WSL, using native e-NOMT state
with Aura authorship and GRANDPA finality. The storage integration is hardened
and tested as described below. This is a development network, not an audited
production release.

## Upstream integration scope

The standalone integration merges upstream SDK master at
b07bc46ed883db53dccf87bca8313608dcde170c while retaining the standalone
implementation commit as a separate parent. Validation of that integration is
recorded separately from the original qualification below.

See [the upstream integration review](UPSTREAM_SYNC_2026-09-12.md) for pinned
inputs, reviewer commands, and the current validation status.

This branch supports the e-NOMT standalone node. Its Cumulus validation entry
point accepts legacy trie proofs and explicitly rejects e-NOMT proofs; the complete
e-NOMT parachain validator belongs to the enomt-parachain SDK branch. Storage
and extrinsic benchmarks that relied on experimental direct native commits are
unsupported for e-NOMT and fail explicitly. The upstream legacy trie storage
benchmarks remain available.

## Build on Windows through WSL

From Ubuntu WSL:

```bash
cd /mnt/c/Users/Dom/Documents/Blockchain/enomt-solo-sdk
export CARGO_TARGET_DIR="$HOME/.cache/enomt-sdk/target"
bash scripts/enomt/build.sh
bash scripts/enomt/test-storage.sh
python3 scripts/enomt/smoke.py
# Use the blocks.jsonl path printed by the successful smoke run:
python3 scripts/enomt/replay.py --source /path/to/run/blocks.jsonl --out /path/to/new/replay-run
bash scripts/enomt/run-dev.sh
```

Build artifacts default to the native Linux home cache at
`/home/dom/.cache/enomt-sdk/target`. Set `CARGO_TARGET_DIR` to another native
Linux location when needed; the timestamp preflight rejects incompatible
Windows-mounted targets before Cargo. The test script uses
`/home/dom/.cache/enomt-sdk/core-target` for native database tests; an explicit
`ENOMT_BUILD_ROOT` changes its target root, and `CARGO_TARGET_DIR` still
takes precedence for SDK tests. The home cache consumes space in the WSL
distribution; a separately mounted native build volume can keep large builds
off the distribution drive.

Chain data and fresh test output defaults remain under
`/mnt/d/CodexBuilds/enomt-solo`. `ENOMT_DATA_DIR` still controls the dev-chain
directory. Source checkouts remain in the Windows workspace. No existing chain
database is reused or migrated.

The original qualification results below are historical. The current upstream
integration passed 64 SDK tests, a full Wasm-enabled build, 30 recorded smoke
checks, and 10 fresh-database replay checks; see
[the upstream integration record](UPSTREAM_SYNC_2026-09-12.md).

The build script repairs unchanged tracked symlink placeholders left by Windows
Git and normalizes CRLF in docify macro inputs. It refuses to overwrite changed
symlink placeholders. This build uses Rust 1.98.0 under Ubuntu WSL; an explicit
Wasm host-import declaration is backported from the newer local SDK checkout.
The explicit target export above also overrides any inherited WSL Cargo target.
New state stores reserve 1 GiB of
trie pages and use 128 MiB page and leaf caches each; these are local development
capacity settings, not sizing guidance for a production network.

## Intended security boundary

- Real Substrate runtime execution with balances, fees, signatures, nonces,
  Aura block authorship and GRANDPA finality.
- Native e-NOMT state commitments using the fork's Blake3 schema; ordinary
  header hashing remains Blake2. ParityDB stores block and node metadata.
- Database choice is enforced by the node service. Roots are not compatible
  with legacy Substrate trie state, even when the header remains 32 bytes.
- Full block replay is the supported sync mode. Snapshot/warp state sync,
  archival state, child storage and execution/range proofs are not supported.
  Unsupported proof requests return errors rather than fabricated state.
- The included runtime does not use child storage. Stored state keys must contain
  1 through 1024 bytes; native e-NOMT's B-tree cannot store an empty key. Empty
  iteration prefixes and starting cursors remain valid. Runtime upgrades must
  respect this contract. Unsupported storage operations in runtime host calls
  can abort the node through the SDK's existing Externalities failure guard.
- Live NOMT recorder snapshots, reset, and legacy trie-node recording metadata
  are unsupported internal APIs. The solochain proposer disables proof recording;
  point-proof RPCs finalize a dedicated read session instead of using those APIs.
  Unsupported runtime storage operations can invoke the SDK's fatal backend
  error handler. This node is not a general-purpose host for arbitrary runtimes;
  privileged runtime upgrades must be reviewed for this storage contract.
- Development accounts are public test identities. Their keys must never
  protect real assets or an externally trusted deployment. In particular,
  Alice is the Sudo account in both development chain specs, so anyone with
  access can sign privileged calls using that public key. Keep these specs
  on loopback; a deployed network needs private authority keys and a reviewed
  governance/genesis configuration.
- Runtime database weights and capacity have not been calibrated for a public
  e-NOMT deployment. The SDK starts from an older experimental branch, not the
  current upstream release. This integration does not certify unrelated SDK
  components, arbitrary runtimes, or production denial-of-service resistance.
- The point-proof utility authenticates values against a separately supplied
  trusted state root. It does not itself verify GRANDPA finality or establish
  which chain/genesis the caller should trust.

## Verification

332 tests passed: 268 native e-NOMT tests, 48 state-database tests, 10 focused
state-backend tests and 6 client-database tests. One pre-existing native stress
test is ignored. The client tests force process termination at three commit
boundaries and verify recovery, including exactly-once metadata reference counts.
The first live development node produced finalized blocks, finalized a signed
transfer, authenticated the recipient balance against its header state root,
rejected an invalid signature and spent nonce, and pruned old state while
retaining block bodies. It also resumed after clean shutdown and SIGKILL while
preserving finalized history and account nonce. Evidence is in
`test-evidence/enomt/pilot-result.json`.
The final two-validator run passed: both nodes finalized a signed transfer,
agreed on its account state, authenticated membership and absence proofs,
rejected malformed proofs, invalid signatures, exact transaction replay and
a different transaction with a spent nonce. Old state was pruned while block
bodies remained available. Finality resumed after killing one validator and
after restarting both; finalized history was preserved. The run exported
21 finalized blocks. See `test-evidence/enomt/two-validator-result.json` and
`test-evidence/enomt/two-validator.log`.

Those 21 blocks were replayed through full execution into a fresh database.
A final block with a modified state root and a valid Aura signature was
rejected specifically for a computed-root mismatch, and its header was absent
from the persisted chain. The original block then imported successfully; the
replayed header and authenticated account state matched the exported root.
See `test-evidence/enomt/replay-result.json` and `test-evidence/enomt/replay.log`.

The multi-key integration check exposed a native witness collection bug when
workers completed out of key order. Each proof now carries its original input
range, preserving read/write associations regardless of completion order.
Two new native regressions (including deliberately reversed delivery) and a
four-worker SDK regression pass. Their counts are included in the 332 above;
reruns of existing tests are not counted twice.

1. Core proof, hashing and iterator regression tests.
2. SDK backend semantic tests, authentic read proofs and rejected invalid input.
3. Fork graph and journal recovery tests, including cross-database commit failures.
4. Two real validators: common roots, finalized signed transfer and account balances.
5. Invalid signatures and replayed transactions rejected.
6. Restart after clean shutdown and forced process termination, preserving finalized history.
7. Review outstanding prototype behavior and document any unverified surfaces explicitly.

The multi-node script only binds loopback listeners, creates a new directory
for each run, and saves logs plus a machine-readable result. It does not
delete previous test data.

The included runtime's storage boundary was also reviewed separately in
`test-evidence/enomt/runtime-storage-boundary.md`. No ordinary non-Sudo call
was found to accept raw state keys or child storage; privileged calls and
custom runtimes remain outside that finding. Cross-store recovery details
are in `test-evidence/enomt/implementation-durability.md`. Exact tested binary
SHA-256 hashes are in `test-evidence/enomt/tested-binaries.json`.

The existing state-access benchmark fixture is isolated into its own package
so storage correctness tests do not compile the unrelated kitchen-sink runtime:
`cargo bench -p sc-client-db-benchmarks --bench state_access`. That benchmark
was not run as part of this validation; existing RocksDB runtime weights remain
uncalibrated for e-NOMT.

## Current local instance

The completed development node is bound to `http://127.0.0.1:9944` for JSON-RPC
and loopback port 30333 for P2P. It has one development authority; the separate
two-validator test above has finished and its nodes are stopped. No relay chain
is required or started.

Its database is `/mnt/d/CodexBuilds/enomt-solo/dev-chain`, with output in
`node.log` inside that directory. The process identity is saved in
`managed-process.json` inside that data directory. This process record is local operational state and is not committed.
To stop this managed instance safely from the SDK directory in WSL:

```bash
python3 scripts/enomt/stop-dev.py
```

The stop helper checks the process start time, executable and data directory
before signaling it, and retains the database. To run it again in a foreground
terminal, use the target export above followed by `bash scripts/enomt/run-dev.sh`;
Ctrl+C then shuts down that foreground instance. The saved process record is
historical after a manual restart.
