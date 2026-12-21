# e-NOMT integration: standalone and parachain

This branch combines the e-NOMT standalone chain and parachain in one SDK
checkout, with one matching native database checkout. Both node templates use
the shared storage implementation. The parachain additionally authenticates
e-NOMT proofs inside its validation Wasm, so the relay chain can retain its
standard database, protocol, and PVF host functions.

The December integration merges [SDK master at b4b6f2deec85](https://github.com/paritytech/polkadot-sdk/commit/b4b6f2deec8548e3a6c47430e88f8476bbb33e95)
and pins a [compatible e-NOMT port](https://github.com/PolkadotDom/enomt/blob/be7e9cec196cfab378f7993ec453d1f872faad09/NOMT_SYNC_2026-12-21.md)
of [NOMT at 85a29344fe79](https://github.com/thrumdev/nomt/commit/85a29344fe79580c95e53ae4cae305cf28a349db).
See the [December test evidence and offline replay](test-evidence/sdk-sync-20261221/README.md)
and the [database compatibility and I/O results](https://github.com/PolkadotDom/enomt/tree/0583b74af6fd04abfeab9d6ba830c81519ad97f0/test-evidence/estimation-20261221).
The [September results](test-evidence/consolidation-20260915/README.md) cover earlier sources.

For public operation read the [Polkadot bulk coretime guide](scripts/enomt-parachain/PUBLIC-LAUNCH.md)
and [runtime limits](templates/parachain/runtime/README.md) before reserving an ID.
The public genesis exporter replaces the local keys. The [community trial](scripts/enomt-parachain/faucet/README.md#try-a-transfer)
creates disposable accounts for TEST tokens, and the [verifier](scripts/enomt-parachain/verify-public.py)
binds their state to a relay header. Never send DOT to this parachain.

This is an experimental integration with restricted development runtimes.
Successful local tests do not establish public-mainnet compatibility, an
independent security audit, production readiness, or a performance improvement.

## Get the matching repositories

Clone both forks into the same parent directory with these names. The SDK's
Cargo dependencies resolve e-NOMT through `../enomt`.

```sh
mkdir enomt-workspace
cd enomt-workspace
git clone --branch enomt-integration https://github.com/PolkadotDom/enomt.git enomt
git clone --branch enomt-integration https://github.com/PolkadotDom/polkadot-sdk.git polkadot-sdk
cd polkadot-sdk
git -C ../enomt checkout "$(tr -d '\r\n' < ENOMT_DB_REVISION)"
```

The SDK branch is [`PolkadotDom/polkadot-sdk:enomt-integration`](https://github.com/PolkadotDom/polkadot-sdk/tree/enomt-integration).
The database branch is [`PolkadotDom/enomt:enomt-integration`](https://github.com/PolkadotDom/enomt/tree/enomt-integration).
Record both commit IDs when reporting a result; a moving branch name is not a
reproducible source pin. The branches preserve the earlier implementation,
showcase, and upstream-update commits rather than squashing their history.
`ENOMT_DB_REVISION` pins the matching database revision for this SDK checkout.
The command above selects that exact commit in the database clone.

The [parachain proof protocol](docs/enomt/parachain-proof-protocol.md) documents
the authenticated witness boundary implemented in this branch.

## What was inherited and what this work adds

This work builds on the existing experimental `nomt_poc` SDK foundation at
`88576beede70c0542bf50c8ec0844d8f6ac14613` and the
[`thrumdev/enomt`](https://github.com/thrumdev/enomt) implementation at
`e3ef76e63cb416bc6215767f3f797b721456405f`. The original NOMT/e-NOMT algorithms
and initial SDK integration are inherited work, not authored by this project.

The subsequent work hardens database recovery and state handling, provides a
tested Aura/GRANDPA standalone chain, implements parachain proof validation and
collator integration, and adds reproducible verification and showcase tooling.
The branches then merge official SDK upstream at the revision listed below.
Consolidation makes both chain types available from the same source tree and
removes machine-specific sibling checkout assumptions.

| Review layer | Preserved commit |
| --- | --- |
| Standalone SDK integration and qualification | [`615b1474490d29c4d201762a69691c60ca31b480`](https://github.com/PolkadotDom/polkadot-sdk/commit/615b1474490d29c4d201762a69691c60ca31b480) |
| Native database hardening | [`d62b9677894140149a2334b7e31bb6613b729bbd`](https://github.com/PolkadotDom/enomt/commit/d62b9677894140149a2334b7e31bb6613b729bbd) |
| Parachain SDK integration and qualification | [`279ee0fe756bd4b37e1d5decde226c6caf2d29a7`](https://github.com/PolkadotDom/polkadot-sdk/commit/279ee0fe756bd4b37e1d5decde226c6caf2d29a7) |
| Parachain native database branch | [`6741d55c2989fefc1d22ec76ef1d3a7c10be2908`](https://github.com/PolkadotDom/enomt/commit/6741d55c2989fefc1d22ec76ef1d3a7c10be2908) |
| Recorded showcase and evidence browser | [`2a6cf7c3c2ac24b93cce164bcd505fa08ed3f940`](https://github.com/PolkadotDom/polkadot-sdk/commit/2a6cf7c3c2ac24b93cce164bcd505fa08ed3f940) |
| Standalone SDK upstream merge and qualification | [`f2b6235c963b87d167c1a64c354b59ac346f8693`](https://github.com/PolkadotDom/polkadot-sdk/commit/f2b6235c963b87d167c1a64c354b59ac346f8693) |
| Parachain SDK upstream merge and qualification | [`dc89d0bcfec2235060a8825552c76184f6d24a73`](https://github.com/PolkadotDom/polkadot-sdk/commit/dc89d0bcfec2235060a8825552c76184f6d24a73) |
| Native database standalone verification | [`4c52e99e1595a78b22b016cbf4f33ed58b9a6669`](https://github.com/PolkadotDom/enomt/commit/4c52e99e1595a78b22b016cbf4f33ed58b9a6669) |
| Native database parachain verification | [`8aaebf76f8db25fbe2528a9bad6b513f26740bee`](https://github.com/PolkadotDom/enomt/commit/8aaebf76f8db25fbe2528a9bad6b513f26740bee) |
| September SDK upstream pin | [`b07bc46ed883db53dccf87bca8313608dcde170c`](https://github.com/paritytech/polkadot-sdk/commit/b07bc46ed883db53dccf87bca8313608dcde170c) |
| December SDK upstream pin | [`b4b6f2deec8548e3a6c47430e88f8476bbb33e95`](https://github.com/paritytech/polkadot-sdk/commit/b4b6f2deec8548e3a6c47430e88f8476bbb33e95) |
| SDK history consolidation | [`cf058036b0e530cbf2b998f1abbdeb80b7cda1ba`](https://github.com/PolkadotDom/polkadot-sdk/commit/cf058036b0e530cbf2b998f1abbdeb80b7cda1ba) |
| Native database history consolidation | [`a68bd31e32cbd436e42a6068c87e706076b19a9e`](https://github.com/PolkadotDom/enomt/commit/a68bd31e32cbd436e42a6068c87e706076b19a9e) |
| Network qualification tooling and tested SDK source | [`cedde7d71feea9dd42d4dffdcfa4de0c23e6662c`](https://github.com/PolkadotDom/polkadot-sdk/commit/cedde7d71feea9dd42d4dffdcfa4de0c23e6662c) |
| Shared native qualification and SDK database pin | [`447a08894b431927ed49870883d2bcaa6a49d5cd`](https://github.com/PolkadotDom/enomt/commit/447a08894b431927ed49870883d2bcaa6a49d5cd) |

The native source and tests on the two earlier database branches were identical;
their documentation and retained evidence differed. The SDK histories contain
shared code changes, so passing one former branch alone does not qualify both
chain types after consolidation.

Useful review commands, from the SDK checkout:

```sh
git log --graph --oneline --decorate enomt-integration
git show --stat 615b1474490d29c4d201762a69691c60ca31b480
git show --stat 279ee0fe756bd4b37e1d5decde226c6caf2d29a7
git show --stat 2a6cf7c3c2ac24b93cce164bcd505fa08ed3f940
git diff b4b6f2deec8548e3a6c47430e88f8476bbb33e95..enomt-integration --stat
git -C ../enomt diff e3ef76e63cb416bc6215767f3f797b721456405f..enomt-integration --stat
```

The full diff against official upstream includes the inherited experimental
foundation. Use the preserved implementation commits and their parents to
distinguish this project's changes from that foundation. Merge commits retain
both parents; `git show --remerge-diff <merge-commit>` helps inspect resolutions.

## Build and run locally

After building the parachain binaries, the complete local network qualification
can be run with one command (use a fresh output directory):

```sh
python3 -B scripts/enomt-parachain/qualify-network.py \
  --bin-dir "$HOME/.cache/enomt-parachain/bin" \
  --out "$HOME/.cache/enomt-parachain/qualification-01"
```

Add `--plan` to inspect commands without starting a network. The runner checks
pinned tools, sandboxing, CLI guards, live transfers and proofs, bound PVF replay,
both restart modes, source/binary consistency, and scoped network shutdown.
Its evidence-validation regressions run with
`python3 -B scripts/enomt-parachain/test-qualification.py`.

Use Linux or Ubuntu under WSL with Rust, the `wasm32v1-none` and
`wasm32-unknown-unknown` targets, and `rust-src`. Install a C/C++ toolchain, Clang,
LLVM, CMake, pkg-config, OpenSSL development headers, Protocol Buffers compiler,
Python 3, and Git. The parachain evidence-binding tool also needs the system
`libxxhash` and `libzstd` shared libraries. Native Linux is the intended execution
environment; native Windows node execution is not qualified by this work.

After installing Rust through rustup, select the tested toolchain for this shell:

```sh
rustup toolchain install 1.100.1 --profile minimal --component rust-src --target wasm32v1-none,wasm32-unknown-unknown
export RUSTUP_TOOLCHAIN=1.100.1
export CARGO_TARGET_DIR="$HOME/.cache/enomt-sdk/target"
export CARGO_BUILD_JOBS=4
```

Keep Cargo targets and native database temporary files on a native Linux
filesystem such as ext4, including under WSL. A Windows-mounted `/mnt/c` or
`/mnt/d` build target can fail timestamp or filesystem requirements. Source can
remain in the Windows checkout; preparation scripts repair unchanged Windows
symlink placeholders and normalize required macro inputs. Large SDK builds need
substantial free disk space and memory; lower `CARGO_BUILD_JOBS` if necessary.
The portable harness defaults use `$HOME/.cache/enomt-*`; see the scripts for
explicit target, binary, and fresh-run output overrides.

Build and test the standalone node:

```sh
bash scripts/enomt/test-storage.sh
# Native tests may skip Wasm compilation. This build must complete with Wasm enabled.
bash scripts/enomt/build.sh
python3 scripts/enomt/smoke.py
# Substitute the successful smoke run's exported blocks and a new output directory.
python3 scripts/enomt/replay.py --source /path/to/run/blocks.jsonl --out /path/to/new/replay-run
# Optional interactive development node; stop with Ctrl-C.
bash scripts/enomt/run-dev.sh
```

Build and start the parachain network:

```sh
python3 scripts/enomt-parachain/setup-tools.py
python3 -B scripts/enomt-parachain/test-focused.py \
  --target "$CARGO_TARGET_DIR" --out /path/to/fresh-focused-evidence --jobs 4
bash scripts/enomt-parachain/build.sh
bash scripts/enomt-parachain/launch.sh
```

The setup tool downloads pinned official Zombienet and relay/worker binaries and
checks their SHA-256 hashes. The local network uses two stock relay validators,
one e-NOMT collator, and one e-NOMT follower. Launching a network is only setup;
complete the CLI guards, sandbox/process checks, finalized transfer/proof checks,
PVF adversarial replay, and clean/forced restart checks in
[the parachain harness guide](scripts/enomt-parachain/README.md). The guide also
documents identity-checked shutdown of the exact test network and replacement
processes. Successful focused native tests do not replace a Wasm-enabled build
or live relay validation.

For the individual chain contracts and detailed reproduction instructions, read
[the standalone guide](ENOMT_SOLO.md) and
[the parachain guide](ENOMT_PARACHAIN.md).

## Supported behavior and security boundary

| Area | Standalone | Parachain |
| --- | --- | --- |
| Consensus and finality | Aura authoring and GRANDPA finality | Aura collator; stock relay backing, inclusion, and finality |
| Native state | e-NOMT state, ParityDB block/node metadata | Same shared native storage implementation |
| State authentication | e-NOMT commitments; full block execution and replay | e-NOMT parent-state proofs and state-transition verification inside validation Wasm |
| Included runtime | Development balances/fees and remarks; public development authorities and Sudo | Deliberately restricted balances/remarks plus required inherents; fixed genesis authorities |
| Sync and history | Full sync; retained/pruned state and archived block bodies under the tested configuration | Full sync; constrained state retention and archived block bodies |

These are fresh-chain integrations, not migrations of existing trie databases.
State commitments and state read proofs differ from the standard Substrate trie.
An e-NOMT proof verifier needs a separately trusted root; it does not independently
establish GRANDPA or relay finality. The test follower executes parachain blocks
independently but trusts its local relay RPC endpoint for relay context. Comparing
the two local relay validators is not a public-network light-client proof.

Do not substitute an arbitrary runtime. Child storage, indexed event topics,
and required range/prefix proof operations are outside the qualified contract.
Unsupported operations fail closed and can abort execution or a node. The
parachain has fixed Aura keys and no general in-runtime upgrade mechanism. It
checks and discards incoming DMP/HRMP payloads. Large mandatory messages can
exceed the 256 KiB block cap. The optional one-shot relay manager unlock allows
the manager to request code and head changes if successful. It can fail,
potentially locking the registration reserve until relay governance intervenes.
The standalone development Sudo key is publicly known. Keep the supplied
development networks on loopback and never use their keys to protect real assets.

Database/runtime weights still need e-NOMT-specific benchmarking and public-load
qualification. The parachain uses conservative proof accounting and enforces
encoded proof/PoV bounds, but this is not a proof of production denial-of-service
resistance. An unchanged local stock relay successfully validating candidates is
evidence for this integration; it does not certify compatibility with the current
Polkadot mainnet runtime, scheduling configuration, or validator limits.

## Evidence and showcase

Read the scope and source revisions in each result before comparing it with a
new checkout:

- [December 21 qualification and proof replay](test-evidence/sdk-sync-20261221/README.md)
  includes the 548 SDK test passes, live network checks and signed transfer evidence.
- [Standalone upstream qualification, September 12](UPSTREAM_SYNC_SOLO_2026-09-12.md):
  64 SDK tests, a Wasm-enabled build, 30 smoke checks, and 10 fresh-database replay
  checks. Native database qualification passed 268 unique tests with one existing
  ignored stress test.
- [Parachain upstream qualification, September 12](UPSTREAM_SYNC_PARACHAIN_2026-09-12.md):
  86 focused tests, a Wasm-enabled build, 14 live network checks, three positive
  PVF replay cases, eleven rejected mutations, and clean/forced restart checks.
- [Combined qualification, September 15](test-evidence/consolidation-20260915/README.md):
  86 SDK tests, both Wasm-enabled builds, 30 standalone smoke and 10 replay
  checks, 14 parachain live checks, all PVF cases, both restart modes, and
  verified cleanup. Source and binary identities stayed unchanged.
- [Showcase dashboard, image, and video](showcase/README.md): recorded historical
  evidence plus optional read-only local RPC observations. Serve the archived
  dashboard with `python3 showcase/serve.py --static --port 8792` and open
  `http://127.0.0.1:8792`.

Retained manifests and hashes support artifact integrity and provenance; an
independent reproduction is stronger evidence than trusting a dashboard or a
manifest supplied by the same author. Nothing here is a public-mainnet deployment
or a measured speedup claim.
