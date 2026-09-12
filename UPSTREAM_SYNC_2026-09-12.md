# e-NOMT parachain: upstream synchronization and qualification

**Validation: PASSED for the restricted local parachain described below.** Fresh
Wasm-enabled binaries ran with an unchanged stock relay. Transfer, finality,
proof verification, adversarial PVF replay, and clean/SIGKILL recovery passed.
This is a development-network qualification, not an independent security audit.

## Source and commit layers

The upstream remote is the official repository,
<https://github.com/paritytech/polkadot-sdk.git>. Its fetched `master` revision for
this update is **`b07bc46ed883db53dccf87bca8313608dcde170c`**
(`cumulus: refactor slot based builder loop (#13163)`). This is a pinned source
revision; the remote branch may advance after this note was written.

The feature branch retains separate implementation, presentation, and update
layers:

| Layer | Commit or status |
| --- | --- |
| Working e-NOMT parachain implementation and original qualification | `279ee0fe756bd4b37e1d5decde226c6caf2d29a7` |
| Evidence-backed showcase and shareable video | `2a6cf7c3c2ac24b93cce164bcd505fa08ed3f940` |
| Merge of the pinned upstream revision, conflict resolutions, API adaptations, and fresh qualification | **This merge commit** (`git log --first-parent`) |

The earlier commits are preserved; the upstream synchronization is not a rewrite
or squash of their history. The shared upstream merge base inspected for this
update was `405e0bde29658b12e6fa0944623b1c5225dcaa3e`. The sibling
`enomt-para-db` supplies the existing e-NOMT implementation. Its verification
commit is `8aaebf76f8db25fbe2528a9bad6b513f26740bee`; official e-NOMT `master`
`e3ef76e63cb416bc6215767f3f797b721456405f` was already an ancestor. No database
code merge was needed. Its [separate verification record](../enomt-para-db/UPSTREAM_SYNC_2026-09-12.md)
covers 268 passing database tests, one pre-existing ignored test, and two no-std
checks; these are not counted again in the SDK totals below.

## Security and API adaptations reviewed

- **Stock-relay proof boundaries.** Both top-level and child-trie RPC proofs use
  the stock relay's untagged node-array format and must name the requested relay
  block. The inherent builder merges only raw trie proofs and rejects a collection
  containing an e-NOMT proof. Focused regressions cover wire decoding, block
  binding, trie-node deduplication, and mixed-proof rejection.
- **Moved hashing APIs.** Qualification and transaction helpers, plus backend
  test fixtures, call the SDK's `sp-crypto-hashing` crate directly after upstream
  removed the `sp-core` reexports. The selected hashing algorithms are unchanged.
- **Upstream slot-based interfaces.** The supported template still uses
  lookahead. The separate slot-based path now extracts trie transactions and
  proofs fallibly and rejects an e-NOMT backend before import or auxiliary
  writes. This avoids silently treating the two proof formats as interchangeable.
- **Parent-state seal verification.** The PVF follows the new `ExecuteBlock`
  interface: `verify_and_remove_seal` runs against the authenticated parent
  backend with a separate temporary overlay, followed by
  `execute_verified_block` with the execution overlay. Both trie and e-NOMT
  paths retain seal verification. The e-NOMT path still independently compares
  the resulting storage root with the candidate header.
- **Common candidate checks.** Upstream parent linkage, header-size limits,
  `BlockBundleInfo` consistency, and V3 scheduling-shape validation run before
  backend dispatch. If scheduling signature verification is requested, its
  authority reads use the authenticated parent backend. The restricted template
  keeps `SchedulingSignatureVerifier = ()` and the lookahead V2 candidate path;
  this is not a qualification of V3 scheduling.
- **Validation outputs.** Upstream scheduling-signal normalization, authenticated
  override behavior, and HRMP recipient ordering are retained. Legacy trie
  validation remains a distinct backend path. Upstream transaction-index host
  overrides remain no-ops under their feature; storage/default-child host
  signatures did not require a new ABI in the inspected changes.
- **Caller-owned proof recorder.** The updated proposer no longer returns a
  proof in `BuiltBlock`. Lookahead selects a recorder for the actual backend,
  passes it through Aura and the proposer, and Aura drains that same recorder
  after block construction. The block builder attaches the recorder to fresh
  parent state before obtaining storage changes, then finalizes the complete
  e-NOMT witness afterward. This covers uncached root recomputation as well as
  finalization reads and final write paths.
- **Deterministic metering and import checks.** `ProofSizeExt` uses the e-NOMT
  recorder's fixed 5 MiB `ProofSizeProvider` result. Packing uses the separate
  size estimate. The template keeps proof-weight reclamation disabled. Import
  proof recording remains enabled, and re-executed imports retain an explicit
  storage-root equality check.
- **Bounded authenticated proofs.** Version 1 keyed values and explicit absence
  remain authenticated against the parent root. Limits remain 5 MiB encoded
  proof size, 4,096 values/paths, a 16 MiB decoder allocation budget, and 128
  verifier partition levels. Stored keys must contain 1–1,024 bytes. Missing
  required values, unauthenticated absence, unsupported ranges, and child
  storage fail closed.
- **Qualification tooling.** The real-candidate PVF checker now expects eleven
  negatives: the existing eight proof/root mutations plus missing, corrupt, and
  duplicate Aura seals. Root mutations still carry valid replacement Aura
  signatures. Only the expected Wasm unreachable trap counts as a rejection;
  preparation failures, timeouts, and malformed outputs fail the check. The
  helper explicitly rejects V3 exports whose required scheduling parameters are
  absent from its PoV-plus-PVD input format.
- **Reproducible storage harness.** The parachain SDK's storage-test script
  selects the sibling `enomt-para-db`; the standalone script selects
  `enomt-solo-db`. Both pass `--locked` to existing Cargo test/check commands.
  Native database commands receive a fresh, command-scoped ext4 `TMPDIR` under
  WSL `/tmp`, avoiding the observed DrvFS anonymous-file setup failure without
  changing the caller's or SDK tests' temporary-directory settings.
- **Build provenance before commit.** `record-build.py` includes staged and
  unstaged changes relative to `HEAD`, untracked files, and merge-parent
  information. A validation build made before the update commit must not be
  attributed only to the old `HEAD`.

Relevant code is in `cumulus/pallets/parachain-system/src/validate_block/`,
`cumulus/client/consensus/aura/src/`,
`substrate/client/block-builder/src/lib.rs`,
`substrate/primitives/state-machine/src/state_backend.rs`, and
`tools/enomt-pvf-check/src/main.rs`.

## Runtime and deployment scope

The target remains a fresh, restricted local development parachain. It supports
balance transfers and remarks, plus required timestamp and parachain-validation
inherents. Authorities are fixed at genesis, unincluded capacity and processing
velocity are both one, and e-NOMT validation requires exactly one block per
candidate. Multiple blocks per Aura slot are disabled.

There is no exposed Sudo, arbitrary runtime-upgrade path, session rotation, XCM,
child storage, indexed event topics, or nonempty prefix iteration. Incoming DMP
and HRMP messages are rejected. The block-length limit remains 256 KiB. Existing
trie-state migration and database-weight benchmarking are outside this update.

Fresh qualification used the separately pinned stock Polkadot stable2512
`1.21.0-1b9a876861a` relay and workers, with both relay validators in Secure
Validator Mode. The updated SDK's embedded relay components are not a replacement for
those binaries in this qualification. Each parachain node uses a trusted local
relay RPC endpoint; the follower independently executes parachain blocks but is
not an independent relay-finality light client.

## Fresh validation record

The [portable evidence bundle](test-evidence/upstream-sync-2026-09-12/) contains
original results and logs, SHA256 manifests, input artifacts, and provenance.
The original run is `/mnt/d/CodexBuilds/enomt-upstream-sync-20260912/para-network-01`;
its dedicated binaries are in the sibling `para-bin` directory. The network was
stopped using checked process identities after qualification.

| Check | Result and evidence |
| --- | --- |
| Locked native build and actual no-std validation Wasm | Passed; [build and preflight](test-evidence/upstream-sync-2026-09-12/build-and-preflight/) |
| Focused native SDK tests, including PVF-helper tests | **86 passed**: 13 state-backend, 48 state-db, 6 client-db, 13 PVF-backend, 1 relay-RPC, 2 relay-proof merge, 3 PVF-helper; [results](test-evidence/upstream-sync-2026-09-12/focused-tests/) |
| Evidence-binding and worker-option regression tests | **8 passed**; [tool tests](test-evidence/upstream-sync-2026-09-12/evidence-tool-tests/) |
| Invalid database, sync, and pruning CLI configurations | **4 intended guards passed** before services started |
| Stock worker sandbox capabilities | **4 passed**: Landlock, seccomp, user namespace/chroot, secure clone |
| Transfer, relay finality, follower state, read proofs, invalid transactions | **14 passed**; [network evidence](test-evidence/upstream-sync-2026-09-12/network/) |
| Registered code, full PVD, and candidate input binding | Both relays agreed; runtime APIs authenticated full PVD and code hash at candidate relay parent 14; header ancestry bound candidate 2 to finalized relay anchor 95 |
| Actual candidate replay and adversarial validation | **3 positive checks and 11 expected Wasm rejections**; includes missing, corrupt, and duplicate Aura seals |
| Live process and secure-mode checks | Four expected nodes and two secure stock relay validators verified before/after restarts; worker overrides rejected |
| Clean restart of both parachain nodes | Passed at relay-finalized parachain height **30**, strictly above both previous best heads; balances, nonce, and history preserved |
| SIGKILL restart of both parachain nodes | Passed at relay-finalized parachain height **35**, strictly above both previous best heads; balances, nonce, and history preserved |
| Source and binary comparison across qualification | All eight installed binary hashes, Cargo.lock, and implementation source unchanged; later additions were tooling, documentation, and evidence |
| Identity-checked network shutdown | Passed; original and replacement nodes stopped |
| Original showcase integrity | 15 bundled and 15 archived source hashes, 9 tamper tests, script syntax, and MP4 hash passed; [historical showcase check](test-evidence/upstream-sync-2026-09-12/showcase-check.md) |

The finalized transfer was
`0x4af2fa35bc9b2cf40823c9cf0564bb265c2c2dab3609c63ab0dd2f10265dbb25`,
included in parachain block 6 at relay-finalized block 31. The replayed candidate
was block 2, `0x080d9dd34ef331535050ad317fb51adfb86cd930ca57184ecc89b2dd902c6b7b`.
Registered validation code SHA256:
`35a050d85d474449f112ddea1237f6bdbe341fe92aee06aba3a4b543ca763062`.

Three failed build attempts and the interrupted earlier focused-test run are
preserved in [build attempts](test-evidence/upstream-sync-2026-09-12/build-attempts/)
and the focused-test bundle. They are not counted as successful qualification.
The WSL build-target change and its reproducible timestamp/cache probes are
documented in [build filesystem evidence](test-evidence/upstream-sync-2026-09-12/build-filesystem/).
Follow [the harness README](scripts/enomt-parachain/README.md) to reproduce the
sequence with fresh output directories and a native Linux Cargo target.

The earlier 27 focused tests and eight PVF mutation rejections documented in
`ENOMT_PARACHAIN.md` and `showcase/evidence.json` belong to the original qualified
build. They remain historical evidence; the new results above establish this
update's qualification. Neither run constitutes an independent security audit
or a performance benchmark.

## Git reviewer commands

Before the update commit, inspect staged and unstaged resolutions together with:

```sh
git status --short
git diff --name-only --diff-filter=U
git diff 2a6cf7c3c2ac24b93cce164bcd505fa08ed3f940 --
git diff b07bc46ed883db53dccf87bca8313608dcde170c --
```

After the separate update commit, inspect history, the presentation-only layer,
the complete update, and the resulting e-NOMT delta against upstream:

```sh
git log --first-parent --oneline -5
git show --no-patch --format=fuller HEAD
git diff --stat 279ee0fe756bd4b37e1d5decde226c6caf2d29a7 2a6cf7c3c2ac24b93cce164bcd505fa08ed3f940
git diff --stat 2a6cf7c3c2ac24b93cce164bcd505fa08ed3f940 HEAD
git merge-base --is-ancestor 2a6cf7c3c2ac24b93cce164bcd505fa08ed3f940 HEAD
git merge-base --is-ancestor b07bc46ed883db53dccf87bca8313608dcde170c HEAD
git diff upstream/master HEAD
git diff b07bc46ed883db53dccf87bca8313608dcde170c HEAD -- cumulus/pallets/parachain-system/src/validate_block substrate/client/block-builder/src/lib.rs substrate/primitives/state-machine/src/state_backend.rs templates/parachain tools/enomt-pvf-check
```

The `upstream/master` comparison assumes that ref still points to the pinned
revision; use the explicit hash comparison if it has advanced. The merge commit
containing this record is the update layer; the implementation and showcase
commits remain separate ancestors.
