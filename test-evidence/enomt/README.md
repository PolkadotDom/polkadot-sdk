# Recorded standalone validation

These are the completed standalone implementation's recorded validation results,
preserved with the source so the reports do not depend on a separate workspace
research directory. They are not a new test run performed during commit creation.
Source starts from SDK `88576beede70c0542bf50c8ec0844d8f6ac14613`; the matching
database commit is `d62b9677894140149a2334b7e31bb6613b729bbd` on `enomt-secure-solo`.

- `state-db-tests.log`: all 48 state database tests.
- `state-backend-tests.log`: 10 focused state backend tests.
- `client-db-final-tests.log`: six focused client tests, including the four
  recovery tests. `recovery-tests.log` is the earlier four-test run, not four
  additional unique tests.
- `two-validator-result.json` and its log: actual consensus, transfer, proofs,
  invalid-input rejection, pruning and restart checks.
- `replay-result.json` and its log: 21 finalized blocks replayed into fresh state,
  including rejection of a validly signed block with a false state root.
- `pilot-result.json`: the earlier single-node integration and restart run.
- `tested-binaries.json`: SHA-256 hashes of the tested local executables.
- `implementation-durability.md` and `runtime-storage-boundary.md`: reviewed
  invariants, API limits and remaining qualification work.

Together with the database repository's 268 native tests, these represent 332
distinct passing tests. One pre-existing native stress test remained ignored.
Full commands and live smoke/replay scripts are documented in
[ENOMT_SOLO.md](../../ENOMT_SOLO.md).
Historical paths in logs identify the original test environment; build artifacts,
runtime databases, process manifests and private key material are not included.
