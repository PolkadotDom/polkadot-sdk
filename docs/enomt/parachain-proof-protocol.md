# e-NOMT parachain proof protocol (pilot)

Implementation: [state-machine proof encoding](../../substrate/primitives/state-machine/src/lib.rs) and [state backend](../../substrate/primitives/state-machine/src/state_backend.rs), relative to the SDK root. This protocol is an intentional change from the prototype's implicit value ordering. It is not wire compatible with that prototype.

## Encoding and authentication

The existing outer `CompactProof::Nomt` variant contains, in SCALE field order:

1. `version: u8`, currently exactly `1`.
2. `proof: nomt_core::proof::MultiProof`.
3. `values: Vec<(Vec<u8>, Option<Vec<u8>>)>`.

Each value entry names its raw storage key. Entries are strictly ascending and unique. Keys contain 1 through 1024 bytes. `None` explicitly requests authentication of absence; omission of a present value cannot mean absence. There are at most 4096 entries and 4096 terminal paths. The complete encoded inner NOMT proof is at most 5 MiB. Its decoder additionally caps cumulative allocation-hook requests at 16 MiB while decoding nested vectors. An iterative preflight caps recursive proof bisection nesting at 128 before core verification, preventing small comb-shaped proofs from exhausting the Wasm stack. Core proof verification separately validates terminal metadata, path scope, collision information, and the parent root.

Native conversion first authenticates every witnessed read using its original `path_index` and the expected parent root, compares the explicit raw value's Blake3 commitment, and rejects duplicate/mismatched operations. It then creates a multiproof, verifies that multiproof against the same root, and authenticates every explicit entry again. No association depends on worker completion order or terminal order.

The validation backend must authenticate each supplied entry before execution and authenticate every requested read. A missing supplied value for a present key and an out-of-scope request both reject validation. Runtime writes are collected from execution and applied through `verify_multi_proof_update`; the runtime-computed post-state root must match the candidate header.

## Native recording lifecycle

All reads survive nested transaction rollback because their results can influence runtime control flow. Write hints and the final storage delta record each write key's *parent* value, including absence. This supplies authenticated write paths even for write-only runtime operations.

`BlockBuilder` regenerates the full witness in a fresh session against the immutable parent after `finalize_block` and before proof extraction. It therefore includes reads made after an earlier root calculation. The extracted witness can consist entirely of read operations; this is sufficient to authorize the separately verified runtime write delta. Candidate state changes still use the transaction produced by runtime finalization.

## Size accounting

The consensus-visible proof-size host reports the same fixed 5 MiB upper bound in native execution and the PVF. There is no collator-supplied stream of measurements. This pilot removes `StorageWeightReclaim`; the fixed value is an absolute bound, **not** a useful per-extrinsic proof-growth measurement. Runtime upgrades must preserve that restriction until deterministic incremental measurement is implemented and tested.

Client block packing uses the separate native recorder estimate, including accumulated keyed values and staged reads. This estimate is an operational aid, not a security condition. The final compact proof cap and the relay's independent total PoV limits determine acceptance. An oversize candidate must be rejected rather than trusting a packing estimate.

## Limited storage API contract

Child storage and authenticated nonempty ranges remain unsupported. The pilot allows a nonempty prefix query only when the *entire parent-state prefix* is empty. Native recording includes a point proof for the prefix; the PVF must establish that a verified terminal scope covers the entire prefix and contains no matching leaf, including collision keys. It must not infer range completeness by iterating a sparse map of supplied values. Global empty-prefix iteration is unsupported. Unproved range operations must trap in the PVF: the generic externalities prefix-removal code can swallow an iterator `Err` and incorrectly treat it as completion.

The motivating supported range is FRAME System's empty `EventTopics` cleanup. The runtime must not index event topics or add calls/hooks that need unsupported ranges or child storage. Legacy relay-state trie proofs retain their original representation and verifier.

## Verification evidence

The focused native state-backend suite passed all 13 tests on 2026-09-11, with no failures or ignored tests. The log is `research/enomt/parachain-state-backend-tests.log`. It covers multithreaded point-witness association through compact conversion, explicit empty values versus absence, malformed version/order/duplicate/size encodings, the 128/129 bisection boundary, late reads after root calculation, write-only parent paths, rollback reads, root reproduction, and the previous storage-boundary/fork regressions.

This file specifies the implemented protocol contract. Live relay/PVF evidence is recorded separately and is required before claiming a working parachain.
