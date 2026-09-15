# Combined SDK qualification — 2026-09-15

**Passed on the same committed SDK and native database sources.** This is a fresh
run of both chain types, not a relabeling of the earlier separate-branch results.

| Input | Revision |
| --- | --- |
| Tested SDK | `cedde7d71feea9dd42d4dffdcfa4de0c23e6662c` |
| Matching e-NOMT | `447a08894b431927ed49870883d2bcaa6a49d5cd` |
| SDK history consolidation | `cf058036b0e` |

The commit adding this record changes documentation and evidence only. The
tested native code and Cargo inputs remain those of the revisions above.
See [combined provenance and results](result.json) for clean source snapshots,
the compiler/environment, exact commands, exit codes, and all eight binary hashes.

| Check | Fresh result | Evidence |
| --- | --- | --- |
| Shared storage, recovery, PVF and relay compatibility | 86 tests passed | [Focused results](focused/result.json) |
| Both nodes and validation Wasm | Full build passed with `SKIP_WASM_BUILD` unset | [Build log](full-build.log) |
| Standalone live network | 30 checks passed, including clean/forced restart beyond pre-restart best heights | [Smoke result](solo-smoke/result.json) |
| Standalone fresh-database replay | 10 checks passed, including forged-root rejection | [Replay result](solo-replay/result.json) |
| Stock-relay parachain | 14 live checks passed | [Network result](parachain/network/network-result.json) |
| Actual registered PVF replay | 3 positive cases and 11 rejected mutations | [PVF result](parachain/pvf-result.json), [bound inputs](parachain/pvf-inputs/binding.json) |
| Configuration and host sandbox | 4 CLI guards and 4 capability probes passed | [CLI](parachain/cli/cli-result.json), [sandbox](parachain/sandbox/sandbox-result.json) |
| Parachain recovery and cleanup | Clean and forced restart passed; owned nodes stopped | [Complete network qualification](parachain/qualification-result.json) |
| Evidence tooling | 8 binding, 14 qualification, and 9 showcase tests passed; showcase bundle verified | [Binding](binding-tests.log), [qualification](qualification-tests.log), [showcase](showcase-tests.log), [bundle](showcase-evidence.log) |
| Native e-NOMT qualification | 268 tests passed, 0 failed, 1 existing ignored test; two host no_std checks passed | [Database evidence](https://github.com/PolkadotDom/enomt/tree/447a08894b431927ed49870883d2bcaa6a49d5cd/test-evidence/consolidation-20260915) |

Both relay validators used the pinned, unchanged stock stable2512 release in
Secure Validator Mode. [Before](parachain/process-before.json) and
[after](parachain/process-after.json) process checks bind the actual nodes to
the binaries and retained runtime logs. The validation Wasm and candidate PoV
are retained under `parachain/pvf-inputs/` for independent replay.

## Reproduce

Follow the [integration guide](../../ENOMT_INTEGRATION.md), including the exact
database pin, then run the focused suite, full Wasm-enabled builds, standalone
`scripts/enomt/qualify.py`, and parachain `scripts/enomt-parachain/qualify-network.py`.
Use fresh output directories. The copied orchestration script here records this
machine's execution; the scripts under `scripts/` are the portable entry points.

From this evidence directory, verify copied artifact bytes with:

```sh
sha256sum -c SHA256SUMS
```

Chain databases, keystores, generated private network configuration and raw
Zombienet launcher output are intentionally outside this published bundle.
The raw launcher log's digest remains in the qualification record. Runtime logs,
structured results, compiled code/proof inputs and compiler output are retained.
Original machine paths are provenance, not required reproduction locations.

These results cover restricted local development runtimes. They are not a
mainnet deployment, independent audit, production-readiness certification, or
performance benchmark. Matching local relay RPC observations are not an
independent light-client proof of relay finality. Recorded hashes establish
integrity relative to this bundle; independently rerunning the checks provides
stronger evidence.
