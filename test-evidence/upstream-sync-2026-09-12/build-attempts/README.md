# Earlier failed full-build attempts

These are complete, unedited logs from the upstream synchronization build. They are retained as failed attempts, not successful builds. `provenance.json` records their original archive paths, lengths, and SHA-256 values. Original absolute paths are preserved.

| Log | Observed failure | Subsequent source correction |
| --- | --- | --- |
| `para-build-01.log` | Relay inherent called the removed tagged `StorageProof::merge`; relay RPC had an unresolved `ReadProof` and tagged `StorageProof::new`; PVF helper used removed `sp_core` hashing exports. | Explicit raw relay trie proof boundaries and RPC response binding/type fixes; helper hashing moved to `sp_crypto_hashing`. |
| `para-build-02.log` | Six slot-based Aura errors: missing ignored-node alias, raw trie proof/transaction mismatches, and tagged proof merge. | Local legacy trie ignored-node type, explicit NOMT rejection, fallible trie extraction, and raw trie merge. |
| `para-build-03.log` | E0284: the generic `sp_api::ProofRecorder` alias could not infer the block type in a variant pattern. | Match the underlying `sp_state_machine::ProofRecorder::Trie` enum. |

Corrections describe source changes made after each failure; these logs do not prove the corrections compile. A later successful full build with fresh runtime Wasm and separate live qualification are required. No result or success status is invented for these logs.

From this directory on Linux/WSL, verify all archived files except the checksum list itself:

```sh
sha256sum --check SHA256SUMS
```

`.gitattributes` disables line-ending conversion. Checksum integrity is not an external attestation.
