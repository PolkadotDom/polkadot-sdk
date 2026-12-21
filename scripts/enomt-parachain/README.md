# Local e-NOMT parachain network

This network runs two stock Polkadot relay validators and an e-NOMT Aura collator
plus a full e-NOMT follower under Zombienet's native provider in WSL. The relay
uses its standard trie, PVF workers and host ABI. Parachain validation code contains
the e-NOMT proof verifier; registration alone is not evidence of successful validation.

Expected binaries in `$HOME/.cache/enomt-parachain/bin`:
`zombienet`, `polkadot`, `polkadot-prepare-worker`, `polkadot-execute-worker`,
`parachain-template-node`, `enomt-para-tx`, `enomt-para-proof`, `enomt-relay-proof` and `enomt-pvf-check`.

After setup and build, use the complete runner with a fresh output directory.

```sh
python3 -B scripts/enomt-parachain/qualify-network.py \
  --bin-dir "$HOME/.cache/enomt-parachain/bin" --out /path/to/new-run
```

It also serves the RPC gateway on loopback port 8790, claims 1 UNIT from the
local faucet, rejects a duplicate, transfers 0.1 UNIT and verifies the new
account against both relay and e-NOMT proofs. It replays a real candidate and
twelve invalid variants, tests clean and abrupt restarts and stops its processes.
For deployment read [the Polkadot launch guide](PUBLIC-LAUNCH.md). The commands
below are for manual inspection of a separate local network.

### Try the checked network locally

Add `--demo-seconds 900` to the complete runner to keep the verified local network
open for 15 minutes after the restart tests. Wait for **Local trial ready**.
Visit <http://127.0.0.1:8787/> to use the faucet. It accepts a public test address
and uses local Alice on this development network only. Keep these ports private.
Ctrl+C ends the trial early and the runner checks that its nodes have stopped.
Use a new output directory for each run.

To try both transfers, run the following in a second Linux terminal. Set
`GENESIS` to the printed parachain genesis. Use either the browser or the
`claim` command once. The loopback faucet limits the client to a single claim.

```sh
BIN="${ENOMT_PARA_BIN_DIR:-$HOME/.cache/enomt-parachain/bin}"
WALLET="$(mktemp -d)/test"
trial() { python3 -B scripts/enomt-parachain/faucet/community.py "$@" --bin-dir "$BIN" --wallet "$WALLET"; }
trial new --genesis "$GENESIS"
trial claim --faucet http://127.0.0.1:8787
trial transfer --rpc http://127.0.0.1:8790
```

The wallet contains two private disposable test keys. Keep it outside the repository.
The printed receipt shows the second address, finalized block, fee and verified balance.

### Manual setup

Fresh tool directories use
[Polkadot stable2611](https://github.com/paritytech/polkadot-sdk/releases/tag/polkadot-stable2611)
and Zombienet 1.3.138. Setup checks SHA-256 for every executable. Existing stable2512
directories remain usable. For an explicit fallback, run `setup-tools.py --relay-release stable2512`
with a separate `--bin-dir`, then set `ENOMT_PARA_BIN_DIR` and the runner's `--bin-dir` to that
directory. Both process checks require the relay and both PVF workers to match the same
release and report it in `relay_release`.

```sh
export CARGO_TARGET_DIR="$HOME/.cache/enomt-sdk/target"
python3 scripts/enomt-parachain/setup-tools.py
bash scripts/enomt-parachain/build.sh
python3 scripts/enomt-parachain/verify-sandbox.py --out /path/to/sandbox-evidence
python3 scripts/enomt-parachain/verify-cli.py --out /path/to/cli-evidence
bash scripts/enomt-parachain/launch.sh
# In another shell, once Zombienet reports the network running:
python3 -B scripts/enomt-parachain/verify-processes.py \
  --run /path/to/run --bin-dir /path/to/bin --out /path/to/fresh-process-result.json
python3 scripts/enomt-parachain/verify-network.py --out /path/to/run/evidence
```

Builds default to the native Linux home cache at `$HOME/.cache/enomt-sdk/target`.
Target selection is `ENOMT_PARA_TARGET_DIR`, then `CARGO_TARGET_DIR`, then that
default. The preparation preflight checks timestamp precision before Cargo;
ordinary DrvFS targets on this installation fail that check. A mounted native
Linux build volume may be selected when the WSL distribution drive is too small.
The default binary and chain-data locations are unchanged. The upstream update
passed fresh qualification using separate binary and run directories; see
[the complete update record](../../UPSTREAM_SYNC_PARACHAIN_2026-09-12.md). Earlier showcase
evidence continues to describe the original implementation.

Run the focused native test groups after the Cargo target is available.
For a broader check, add `--extended` to the test command. That mode builds
the test Wasm and runs the entire state machine, client database, RPC,
relay RPC and proof codec unit suites, including stock trie regressions.

```sh
python3 -B scripts/enomt-parachain/test-focused.py \
  --target "$CARGO_TARGET_DIR" --out /path/to/fresh-focused-evidence --jobs 3 --plan
python3 -B scripts/enomt-parachain/test-focused.py \
  --target "$CARGO_TARGET_DIR" --out /path/to/fresh-focused-evidence --jobs 3
# Required after focused tests, before installation or live qualification:
unset SKIP_WASM_BUILD
bash scripts/enomt-parachain/build.sh
```

The runner prepares the checkout, then compiles the selected packages in
one `cargo test --locked --no-run --lib --bins` invocation. This keeps their
dependency features unified, avoiding repeated native dependency builds between
groups. It selects exact unit-test executables from Cargo's JSON artifact output
and runs the state-machine, state-db, client-db recovery, PVF backend, stock relay
proof RPC format, relay proof merge, PVF replay helper, runtime, signer, CLI,
relay proof fixtures, RPC size limits, registrar and proof codec tests directly.
Integration-test targets are not selected. It records actual pass/failure counts,
test-binary hashes, compile diagnostics and per-group logs, stopping at the first
failure, missing/ambiguous artifact, or unexpectedly small test count. Evidence
must be fresh and outside source/target trees. `--plan` has no
side effects. The default focused tests set `SKIP_WASM_BUILD=1`. A passing result does not
replace the subsequent full build with Wasm enabled or the live network checks.
Use the same native target for testing and the following build, and align any
`ENOMT_PARA_TARGET_DIR` override with that target.

`launch.sh` creates a fresh timestamped run directory, writes the network definition,
and starts Zombienet. Set `ENOMT_PARA_BIN_DIR` to select another binary directory;
pass `--out /new/run/path` or `--retention 256` to override the generated settings.
Existing directories are not reused or deleted. Stop a run without needing the
original launcher terminal with:

```sh
python3 scripts/enomt-parachain/stop-network.py --run /path/to/run
```

This checks the pinned launcher executable and exact configuration path, stops any
tracked replacement nodes, signals that launcher, and verifies all relay/parachain
nodes belonging to this run have exited. It refuses ambiguous launcher matches or
reused original process IDs and records incomplete cleanup in `stop-result.json`.
The generated network uses relay RPC 9945/9946, parachain RPC 9950/9951 and P2P
30341–30344. Native-provider RPC and P2P use loopback. Parachain nodes connect to
the stock relay via RPC instead of running an embedded relay service.

`verify-network.py` reads `Paras.Heads(1000)` from relay-finalized storage, checks both
relay validators' canonical finalized hash, and matches the resulting parachain
header on collator and follower. It submits an actual signed balance transfer,
requires inclusion under a relay-finalized head, verifies the exact balance/nonce
change and follower state, and checks spent-nonce and forged-signature rejection.
It independently verifies NOMT membership and absence proofs against the
relay-finalized state root, and requires rejection of forged values, wrong roots
and unwitnessed absence claims. Its JSON result is not marked passed before every
check completes. Setup verifies pinned official tool hashes and writes the tools
manifest beside the binary directory; the build produces the parachain and test tools.
`verify-cli.py` requires explicit service-guard rejection of alternate databases,
warp sync, archive state and pruned block bodies before node services start.
It exports a stock relay JSON spec for argument parsing, or accepts an existing
one through `--relay-spec`. Actual Zombienet nodes receive the generated relay
JSON containing the registered parachain; the collator does not require a native
Rococo chain-spec constructor.
`verify-sandbox.py` probes Landlock, seccomp, user-namespace/root isolation and
secure clone using the pinned stock prepare worker. The generator excludes
Zombienet's default insecure-validator flag. A qualified run must also show
both relay nodes actually starting in Secure Validator Mode; successful probes
alone do not establish how an already-running node was configured.

`verify-processes.py` binds exactly four live node processes to the selected
run's generated names, base paths, executable paths, RPC/P2P arguments, and
collator/follower roles. It verifies the supplied relay and both worker files
against the pinned tool hashes and records the supplied parachain executable
hash. Each relay must retain its original generated launcher PID, omit the
insecure flag, and have a Secure Validator Mode startup confirmation in its
generated log. Relay and worker executables must share the supplied binary
directory; worker-path and worker-version-check overrides are rejected so the
default worker lookup selects the pinned files. Output contains derived checks, process identities, hashes and
paths; command lines, environment variables and node keys are omitted. Log
hashes cover the recorded byte prefix because live logs can grow afterward.
Run it before network checks and again after restart checks with a new result
filename. Its process/argument checks complement live RPC and sandbox checks.
All verification/restart/stop/provenance scripts require explicit `--bin-dir`
when using an installation other than their default; they do not inherit the
build/launch script's `ENOMT_PARA_BIN_DIR` setting.

On the dedicated test network, after the transfer checks and with no concurrent
transactions, run both restart scenarios:

```sh
python3 scripts/enomt-parachain/restart-network.py --run /path/to/run --mode clean
python3 scripts/enomt-parachain/restart-network.py --run /path/to/run --mode kill
# Stop replacement processes and the Zombienet launcher when finished:
python3 scripts/enomt-parachain/stop-network.py --run /path/to/run
```

The restart harness checks executable, RPC port, base directory and process start
identity before signaling only the collator and follower. It retains both databases,
replays their original arguments and environment, and requires renewed relay-finalized
progression beyond both nodes' recorded best heights before restart, unchanged prior finalized hashes, identical account balances and spent
nonce, and follower agreement. Results and replacement logs are stored in the run
directory. Replacement processes run outside Zombienet's original process tracking;
use `--stop-restarted` for their identity-checked cleanup, including after partial
startup failure. The harness does not stop either relay validator.

The collator exports each real PoV with its persisted validation data using the SDK's
standard SCALE export format in the run's `povs` directory. `ENOMT_POV_EXPORT_DIR`
controls this output. Those files support independent PVF replay and mutation tests.
Bind replay inputs to the selected live network before stopping its nodes:

```sh
python3 -B scripts/enomt-parachain/bind-pvf-inputs.py \
  --run /path/to/run --bin-dir /path/to/bin --out /path/to/fresh-pvf-inputs --block 2
/path/to/bin/enomt-pvf-check \
  /path/to/fresh-pvf-inputs/registered-validation.wasm \
  /path/to/fresh-pvf-inputs/candidate-2.pov /path/to/fresh-pvf-result.json \
  > /path/to/fresh-pvf-replay.log 2>&1
python3 -B scripts/enomt-parachain/test-evidence-binding.py
```

The binding script requires installed `libxxhash` and `libzstd`, accessed through
Python's standard library. It selects a candidate by walking back from matching
relay-finalized `Paras.Heads` through both parachain nodes, checks the actual
PoV-contained header, and preserves exact input bytes. It verifies registered
code against generated genesis Wasm and both relays' historical code hashes at
the candidate relay parent. Both relays' `persisted_validation_data` and
`validation_code_hash` runtime APIs, using `OccupiedCoreAssumption::Included`,
must match the complete exported PVD and selected code. The encoded SCALE PoV
must fit the authenticated `max_pov_size`; decompression has a separate 40 MiB
bound matching the SDK's PoV bomb limit. Output includes raw registered Wasm,
the selected exported PoV and `binding.json`. Use those exact files with
`enomt-pvf-check`, retaining its stdout/stderr and JSON result separately.
The binding checks matching local finalized RPC observations; it does not
claim an independent cryptographic relay-finality proof or replace PVF replay.
The offline fixture command tests changed historical code, changed API code,
forged PVD size, insufficient authenticated size, mismatched PoV headers and
worker overrides without accessing nodes.

The genesis-head export creates temporary NOMT state so the registered header and
collator agree; this does not change relay database configuration.

The [runtime](../../templates/parachain/runtime/README.md) has fixed Aura authorities,
one block per Aura slot and one unincluded candidate. It supports transfers and remarks.
It authenticates and discards incoming DMP/HRMP payloads. The optional Polkadot manager
unlock is disabled locally. Child storage, indexed event topics, nonempty prefix
iteration and storage weight reclamation are unsupported. Start a fresh chain.
