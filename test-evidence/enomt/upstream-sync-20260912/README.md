# Standalone upstream integration — 2026-09-12

Implementation parent: `615b1474490d29c4d201762a69691c60ca31b480` on
`enomt-secure-solo`.

Official upstream: `https://github.com/paritytech/polkadot-sdk.git`, branch
`master`, commit `b07bc46ed883db53dccf87bca8313608dcde170c`.

The integration is a separate merge, preserving the implementation commit and
its original qualification evidence. The existing sibling e-NOMT dependency
remains `../enomt-solo-db`.

## Resolutions

- Preserved the cross-store recovery journal, native root checks, finalized-only
  canonicalization, fork reconstruction, pinning, and durable ParityDB adapter.
- Adopted upstream body-gap/index handling, pruning filters, pending runtime-code
  selection, RocksDB maintenance adapter, and refcount transaction ordering.
- Updated block production to upstream's caller-owned proof recorder API, while
  selecting the recorder for the actual state backend.
- Kept the standalone service's NOMT/full-sync/pruning restrictions while adapting
  the network service and GRANDPA configuration interfaces.
- Retained upstream legacy trie storage benchmarks. NOMT storage and extrinsic
  benchmark entry points reject unsupported execution rather than using the old
  proof-of-concept's direct native commits.
- Replaced the inherited experimental Cumulus NOMT verifier with upstream's
  legacy trie path and explicit rejection of NOMT candidate proofs. Complete
  e-NOMT parachain validation remains on the separate parachain branch.
- Adapted legacy trie test transactions and proof fixtures without dropping tests.

## Validation status

**Passed on 2026-09-12.** The exact recorded runner commands and executable
hashes are in [qualification result](solo-qualification-02/result.json).

| Stage | Result |
| --- | --- |
| Native e-NOMT sibling qualification | 268 unique tests passed; one pre-existing ignored |
| State backend tests | 10 passed |
| State database tests | 48 passed |
| Client database recovery and legacy fixture tests | 6 passed |
| Full standalone node and helpers, runtime Wasm enabled | Passed; 3m 53s |
| Fresh two-validator smoke network | 30 recorded checks passed, plus successful readiness/finality waits |
| Fresh-database block replay | 10 checks passed; 21 blocks imported |

The SDK total is 64 unique tests, without adding repeated test executions from
the first attempt. Native evidence is committed separately in
`../enomt-solo-db` at `4c52e99e1595a78b22b016cbf4f33ed58b9a6669`.

[Attempt 01](solo-qualification-01/result.json) retains the initial 64 passing
tests and full-build failure. The relay state proof fixture returned a trie
proof but declared the broader wrapper in two signatures. Changing those
signatures to `sp_trie::StorageProof` restored the legacy relay API. The complete
[attempt 02](solo-qualification-02/result.json) then passed with no source changes
during compilation or live checks. No relay commitment or NOMT security check
was relaxed.

[Smoke evidence](solo-smoke-01/result.json) covers finalized signed transfers,
follower agreement, runtime root verification, offline membership/absence proofs,
malformed proof and transaction rejection, finalized state pruning, retained block
bodies, and recovery. Finalized height 21 exceeds both pre-restart best thresholds:
17 for the killed follower and 20 for the clean restart of both nodes.

[Replay evidence](solo-replay-01/result.json) confirms a validly sealed block with
a forged state root fails specifically at the computed-root check. The original
block imports afterward, the rejected header is absent from persisted storage,
and the recovered account proof authenticates against the original header root.

The runner's source snapshots before and after qualification are identical,
including the staged merge/index tree and merge parents. All four binary hashes
also match before and after live execution. Only documentation and evidence
packaging changed file contents after that run. The snapshot also hashes unstaged
source contents: the slots recorder adapter was already present and qualified,
but staged only during final review after its current SHA-256 matched both
recorded snapshots. That staging operation changed the index, not tested source
bytes; an index-tree comparison alone does not cover this case.
[Evidence manifest](evidence-manifest.json) records
the exact copied log/result/fixture bytes; [binary manifest](binaries.json)
records the separately installed executables. That binary manifest is a portable
projection with only its qualification link adjusted to this archive; executable
hashes match the original installed manifest. Other evidence is copied byte for
byte, so original result paths refer to the retained external run directories.

Chain databases, build caches, and executable files are not committed here.
The original standalone qualification evidence remains separate and unchanged.
These tests do not constitute an independent audit, exhaustive fault injection,
power-loss/disk-full testing, a long-running operational trial, or production
qualification.

Cargo build outputs require native Linux storage; this run used the dedicated
ext4 mount at `/mnt/enomt-upstream-build/sdk-target`. The volume was normally
unmounted after qualification and its cache image retained. The qualified binaries
remain installed at `/mnt/d/CodexBuilds/enomt-upstream-sync-20260912/solo-bin`.
Use the default native home cache for a new build, or remount the optional native
volume deliberately before selecting its target. Explicit file timestamps on this environment's
DrvFS mount lose fractional seconds and cause repeated Cargo fingerprint misses.
The shared [filesystem diagnosis and optional remount instructions](build-filesystem/build-filesystem.md)
retain timestamp and Cargo-cache probes. The volume's verified normal unmount is
recorded in [closure evidence](build-filesystem/build-volume-closed.json).
Logs and new network data belong under
`/mnt/d/CodexBuilds/enomt-upstream-sync-20260912`. Previous qualified
binaries, chain databases, and evidence are not reused as validation of this merge.
