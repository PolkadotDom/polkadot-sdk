# Standalone e-NOMT durability and fork management

Implementation workspace: `enomt-solo-sdk`. This describes the code changes, not an independent security certification.

## State and metadata commit protocol

The NOMT database stores the canonical authenticated state. ParityDB stores headers, bodies, finality metadata and the noncanonical overlay journal. NOMT mode now uses a synchronous ParityDB adapter: it disables background workers, serializes commits, processes each queued commit, fsyncs its WAL, enacts and cleans logs, and services index maintenance. Other database modes retain their background-worker configuration.

Before a canonical state commit, a ParityDB transaction persists a versioned redo intent containing the old root, new root, logical state changes, and all metadata operations. Only after this durable intent exists does NOMT commit the overlay. The final ParityDB transaction publishes metadata, records the committed NOMT root, and deletes the intent atomically.

On opening a database:

1. If an intent exists and NOMT is at its old root, reconstruct the intended state changes, verify the resulting root, and commit NOMT.
2. If NOMT is already at the intended new root, do not commit it again.
3. Publish the recorded metadata operations and remove the intent in one transaction. Reference-counted operations consequently execute once.
4. Reject unknown roots, malformed intent encodings, or disagreement between the committed-root marker and NOMT. Recovery never guesses or erases database contents.

An incomplete commit prevents further normal commits and state snapshots until restart/recovery. The metadata adapter rejects invalid reference-count column operations before queuing any writes and becomes poisoned after a storage error. This forward-recovery design does not require NOMT rollback history.

## Forks and state lifetimes

- Restart reconstructs each sibling from the complete parent overlay ancestry and verifies the journaled root.
- Insertions validate exact parent height, duplicate block hashes and the existing 32-siblings-per-height journal bound.
- Canonicalization validates the selected block before mutating memory, removes discarded descendants from both memory and the journal, and removes stale parent entries.
- A snapshot mutex serializes copying an overlay chain with acquiring the corresponding NOMT read guard. Canonicalization takes this mutex before the state-db write lock, avoiding the former snapshot race.
- Canonicalization drains finalized ancestors only, retaining the configured constrained-pruning window. Best-chain depth alone never authorizes discarding forks.
- Normal pruning tries exclusive NOMT access and defers while an execution session exists. Explicit block pins are checked and counted and also defer pruning. Reset preserves pins and the snapshot mutex.
- A resolved state backend must match its block header's state root before it is returned.
- Leaf removal and highest-level revert update the journal and reject pinned or ancestor-breaking operations. Canonical history is not rewindable through these APIs.

## Verification

Focused tests are in `substrate/client/state-db/src/nomt_state_db.rs` and `substrate/client/db/src/nomt_recovery.rs`:

```sh
cargo test -p sc-state-db
SKIP_WASM_BUILD=1 cargo test -p sc-client-db -- nomt_recovery children_write_read_remove delete_only_when_negative_rc
```

Executed the complete `sc-state-db` suite on 2026-09-10: **48 passed, 0 failed, 0 ignored**, including all five new NOMT tests and the existing trie/pruning tests. See [state-db-tests.log](state-db-tests.log).

The final client-db run passed **6 tests, 0 failed, 0 ignored, 42 filtered out**: four recovery tests plus the existing child metadata and reference-count fixtures. This run includes the fix restoring explicit empty trie transactions for unchanged trie imports. See [client-db-final-tests.log](client-db-final-tests.log). The earlier [four-test recovery run](recovery-tests.log) is included in these six; it is not an additional four distinct tests. The 42 filtered client-db tests were compiled but not executed by this focused run. `SKIP_WASM_BUILD=1` applies only to this native database test invocation; it is not evidence of a runtime Wasm build.

The focused tests cover sibling reconstruction, ancestry/root corruption checks, fork count limits, invalid canonicalization without mutation, pinning, descendant pruning, remove/revert, reference-counted recovery idempotency and all three cross-store boundaries. A subprocess test exits without running Rust database destructors at each boundary and reopens both stores. Process-exit testing does not simulate every filesystem/device power-loss behavior or inject every possible mid-system-call I/O failure.

Archive modes remain unsupported. Long-lived sessions or explicit pins can delay pruning and increase retained overlay memory; the implementation prefers retaining correct state over invalidating a live consumer. The fixed sibling bound is enforced consistently on insertion and restart. Large-scale stress testing, power-failure/storage-fault testing and independent review remain separate release requirements.

A final bounded source review rechecked redo ordering, canonicalization/snapshot lock order, finalized-only pruning, fork journal reconstruction, pin handling and fail-closed root checks after the six-test run. It found no additional concrete blocker in those reviewed paths. This review does not establish exhaustive concurrency safety, adversarial resource bounds, or behavior under disk-full/device faults. Full node, consensus and two-validator smoke evidence is recorded separately by the integration task.
