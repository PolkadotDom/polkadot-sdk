# Standalone SDK upstream integration — 2026-09-12

**Validation: PASSED. Results are recorded in this integration merge commit.**

Fresh qualification passed 64 SDK tests, a Wasm-enabled standalone build,
30 recorded two-validator smoke checks, and 10 fresh-database replay checks.
The sibling native database qualification passed 268 unique tests, with one
pre-existing ignored test. See the [retained evidence](test-evidence/enomt/upstream-sync-20260912/README.md).

## Pinned inputs and review layers

| Layer | Revision |
| --- | --- |
| Existing standalone SDK implementation | `615b1474490d29c4d201762a69691c60ca31b480` |
| Official SDK upstream `master` | `b07bc46ed883db53dccf87bca8313608dcde170c` |
| Existing e-NOMT hardening | `d62b9677894140149a2334b7e31bb6613b729bbd` |
| e-NOMT upstream verification and fresh native evidence | `4c52e99e1595a78b22b016cbf4f33ed58b9a6669` |
| Official e-NOMT upstream `master` | `e3ef76e63cb416bc6215767f3f797b721456405f` |
| New SDK integration merge | This merge commit (`git log --first-parent`) |

The SDK branch is `enomt-secure-solo`. The added `upstream` remote is
`https://github.com/paritytech/polkadot-sdk.git`; the existing `origin` remote
is unchanged. The integration uses a merge, preserving the original implementation
commit as its first parent and the pinned official SDK revision as its second
parent. The original implementation and its evidence remain a separate review
layer. No history is rewritten and nothing is pushed.

Cargo continues to resolve native e-NOMT from the sibling `../enomt-solo-db`
checkout, also on `enomt-secure-solo`. The official native upstream was already
an ancestor of the hardening commit. Its verification commit contains new
regression evidence and documentation, without native source or lockfile changes.

While the merge is pending, review all staged and unstaged changes against the
implementation parent, rather than relying on an unstaged-only diff:

```bash
git --no-optional-locks rev-parse HEAD MERGE_HEAD
git --no-optional-locks diff HEAD --stat
git --no-optional-locks diff HEAD -- substrate/client/db substrate/client/state-db
git --no-optional-locks diff HEAD -- substrate/client/block-builder substrate/primitives/state-machine
git --no-optional-locks diff HEAD -- templates/solochain scripts/enomt
git --no-optional-locks diff --cached --check
```

After the integration merge is committed, these commands review the preserved
layers and show conflict resolutions separately from ordinary upstream changes:

```bash
git show --stat 615b1474490d29c4d201762a69691c60ca31b480
git show --no-patch --format='%H%n%P' enomt-secure-solo
git show --remerge-diff enomt-secure-solo
git diff enomt-secure-solo^1 enomt-secure-solo -- substrate/client/db substrate/client/state-db templates/solochain
git diff b07bc46ed883db53dccf87bca8313608dcde170c enomt-secure-solo --stat
git -C ../enomt-solo-db show --stat 4c52e99e1595a78b22b016cbf4f33ed58b9a6669
```

## Integration changes

The storage merge retains the cross-store recovery journal, root checks against
requested block headers, fork reconstruction, finalized-only canonicalization,
and coordination between state snapshots, pins, and pruning. The ParityDB
adapter retains synchronous durable commits, transaction prevalidation, reindex
maintenance, and fail-closed behavior after commit errors.

The client now incorporates upstream body-gap and indexed-body handling,
pruning filters, and pending runtime-code selection. The database abstraction
retains the e-NOMT transaction wrapper while adopting upstream RocksDB
maintenance and correct ordering of repeated reference-count operations within
one transaction. A proof-only dummy transaction acts as the identity when
consolidating changes.

Block production follows upstream's caller-owned proof-recorder API. Recorder
defaults explicitly select legacy trie proofs; e-NOMT read-proof and explicit
block-builder recorder paths select the actual state backend. The standalone
Aura service does not enable parachain proof production. Its service adopts the
new network return values and GRANDPA pruning filter while retaining mandatory
NOMT storage, full synchronization, bounded state pruning, and retained block
bodies. Legacy trie test fixtures are adapted to the transaction and proof
wrappers without removing their assertions.

Shared Cumulus adapters also preserve the stock relay's untagged trie-proof RPC
format for normal and child reads, check the requested block hash, and reject
non-trie inputs when merging relay proofs. These compatibility adaptations do
not turn this standalone branch into a qualified e-NOMT parachain. Custom helper
binaries and backend test fixtures use `sp-crypto-hashing` directly following
upstream's removal of the corresponding `sp-core` reexports.

Upstream legacy trie storage benchmarks are retained, including key sampling
and child-tree handling. NOMT storage and extrinsic benchmark entry points fail
explicitly instead of performing the inherited experiment's direct native
commits. No NOMT performance qualification is claimed.

## Standalone and parachain scope

This branch qualifies the e-NOMT Aura/GRANDPA standalone chain. Its Cumulus
validation entry point uses upstream legacy trie validation and explicitly
rejects `CompactProof::Nomt`. The inherited experimental NOMT PVF verifier is
removed. Complete e-NOMT parachain validation, its witness protocol, and real
relay-chain qualification remain on the separate `enomt-parachain` SDK branch.

The standalone branch does not gain authenticated range proofs, child-state
support, warp synchronization, or arbitrary-runtime compatibility through this
upstream merge. Generic manual-seal and storage-chain-sync proof paths are not
part of this standalone qualification.

## Fresh qualification results and reproduction

| Check | Current status |
| --- | --- |
| Merge source conflict resolution | Complete; no unresolved index entries |
| Full Cargo dependency metadata and lockfile resolution | Passed; generated from the pinned upstream lockfile |
| Scoped whitespace checks and resolved Rust syntax parsing | Passed |
| Native e-NOMT regression suite | 268 unique tests passed; one pre-existing stress test ignored |
| Native `nomt-core` host `no_std` feature checks | Passed for both recorded feature combinations |
| Integrated SDK build and focused SDK tests | Passed: 64 tests and full Wasm-enabled build |
| Fresh standalone transfer, proof, pruning, and restart network checks | Passed: 30 recorded checks and finality/readiness waits |
| Fresh independent full block replay and invalid-root import rejection | Passed: 10 checks; 21 replayed blocks |

Native results are recorded in
[the database verification report](../enomt-solo-db/UPSTREAM_SYNC_2026-09-12.md).
They cover shared native source, not this SDK integration or runtime execution.
The original standalone qualification is retained under `test-evidence/enomt`;
those prior results must not be counted as successful tests of this merge.
New SDK evidence belongs in
[the integration evidence directory](test-evidence/enomt/upstream-sync-20260912/README.md).

The smoke harness now records the maximum best-block height of both nodes
before each restart. After both the killed-follower restart and the clean
two-node restart, both nodes must finalize beyond that height. This prevents
pre-existing, unfinalized blocks from satisfying the restart-progress check.
The captured thresholds are `killed_restart_best_before` and
`clean_restart_best_before` in the result JSON.

The Cargo target must be on native Linux storage. A timestamp probe on this WSL
installation found that D: DrvFS discarded fractional seconds from all five
explicit `os.utime(ns=...)` requests while normal writes retained them; ext4
preserved all five requests exactly. Cargo's fingerprint diagnostics showed
unchanged generated files appearing newer than its truncated build records,
triggering repeated rebuilds. The dedicated ext4 build mount is
`/mnt/enomt-upstream-build`; mount availability must be verified before building.
Moving to another ordinary directory under `/mnt/d` does not resolve this.
Source, logs, and fresh network evidence may remain on Windows-mounted storage.

Run the following under WSL Ubuntu, with the shared native build target available and
no other Cargo build using it. Each live output directory must be fresh; the
harnesses refuse to overwrite an existing run. No existing database is migrated.

```bash
cd /mnt/c/Users/Dom/Documents/Blockchain/enomt-solo-sdk
export CARGO_TARGET_DIR=/mnt/enomt-upstream-build/sdk-target
export CARGO_BUILD_JOBS=2 CARGO_PROFILE_DEV_DEBUG=0 CARGO_INCREMENTAL=0
export WASM_BUILD_WORKSPACE_HINT="$PWD"
python3 scripts/enomt/prepare-wsl.py
SKIP_WASM_BUILD=1 cargo test --locked -p sp-state-machine --lib state_backend::tests::
SKIP_WASM_BUILD=1 cargo test --locked -p sc-state-db
SKIP_WASM_BUILD=1 cargo test --locked -p sc-client-db -- nomt_recovery children_write_read_remove delete_only_when_negative_rc
unset SKIP_WASM_BUILD
cargo build --locked -p solochain-template-node
python3 scripts/enomt/smoke.py --target "$CARGO_TARGET_DIR" --out /mnt/d/CodexBuilds/enomt-upstream-sync-20260912/solo-smoke-01
python3 scripts/enomt/replay.py --target "$CARGO_TARGET_DIR" --source /mnt/d/CodexBuilds/enomt-upstream-sync-20260912/solo-smoke-01/blocks.jsonl --out /mnt/d/CodexBuilds/enomt-upstream-sync-20260912/solo-replay-01
```

The smoke network requires unused loopback RPC ports 9957/9958 and P2P ports
30337/30338. It checks exact finalized transfers and balances, signed transaction
rejection, independently verified membership and absence proofs, corrupted
proof rejection, runtime root checks, state pruning, and clean/killed restarts.
Replay uses a fresh database and a validly re-sealed block with an incorrect
state root to exercise rejection during full block import.

For a single recorded run of the same sequence, first inspect the plan, then
remove `--plan` only after exclusive access to the shared Cargo target is granted:

```bash
python3 scripts/enomt/qualify.py --plan \
  --target /mnt/enomt-upstream-build/sdk-target \
  --out /mnt/d/CodexBuilds/enomt-upstream-sync-20260912/solo-qualification-new \
  --smoke-out /mnt/d/CodexBuilds/enomt-upstream-sync-20260912/solo-smoke-new \
  --replay-out /mnt/d/CodexBuilds/enomt-upstream-sync-20260912/solo-replay-new
```

The runner retains each command, log, return code, test count, and fresh network
result. It compiles the three focused test packages together with `cargo test
--no-run --lib`, then selects each exact unit executable from Cargo's retained
JSON artifact stream using its manifest, target name, and target kind. This
preserves the same test filters while avoiding repeated native compilations for
three separate package graphs. Source identities include `git diff HEAD` changes, untracked files, the
index tree, and pending merge parents. It records the target mount and executable
hashes, and rejects source or binary changes during qualification. It checks
minimum test counts so an empty test filter cannot appear successful. `--plan`
does not create the three exclusive output directories or invoke Cargo/network
processes. Native database regression results remain separately recorded.

Qualification attempt `solo-qualification-01` passed all 64 tests but its full
build found an inconsistent relay fixture return type: the helper extracted a
legacy trie proof while declaring the broader state-machine wrapper. Both return
signatures were corrected to `sp_trie::StorageProof`, matching the relay's
unchanged commitment scheme. The complete fresh attempt `solo-qualification-02`
then passed. Both attempts are retained, including the original failure.

The successful runner recorded identical source snapshots before compilation
and after live validation, plus unchanged hashes for all four executables. Its
snapshot covers staged merge changes and merge parents. Subsequent changes are
this documentation and copied evidence only. The slots recorder adapter was
already present in both recorded source snapshots but remained unstaged during
qualification. Final review verified its exact content hash against both
snapshots before staging those unchanged, tested bytes; the final index therefore
also includes that staging-only difference. The live smoke run reached finalized
block 21, beyond the forced-restart pre-best threshold 17 and clean-restart
threshold 20. Replay imported all 21 blocks into a fresh database, rejected a
validly Aura-sealed forged state root, and then accepted the original block.

Qualified executables and their hash manifest are preserved in
`/mnt/d/CodexBuilds/enomt-upstream-sync-20260912/solo-bin`, independently of the
temporary build mount. Logs and fresh chain stores retain their original run
directories. All qualification node processes stopped normally after the checks.
The native volume was normally unmounted afterward with its cache image preserved;
use the default native home cache for a new build, or follow the
[optional remount instructions](test-evidence/enomt/upstream-sync-20260912/build-filesystem/build-filesystem.md)
before using the qualification target path above.

A previous successful two-validator run occupied approximately 2.6 GiB; reserve
roughly 4 GiB for one smoke run plus replay. A new native SDK target is estimated
at 20–30 GiB, depending on compiled profiles and tests. These are planning
estimates, not fixed limits. Preserve previous qualified binaries, databases,
and evidence, and monitor actual disk usage during qualification.

An independent cryptographic/security audit, exhaustive fault injection,
device power-failure and disk-full qualification, long-running operational
testing, and production deployment are outside this integration check. No
production-readiness claim follows from the regression suite.
