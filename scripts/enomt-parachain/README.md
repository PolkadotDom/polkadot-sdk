# Local e-NOMT parachain network

This network runs two stock Polkadot relay validators and an e-NOMT Aura collator
plus a full e-NOMT follower under Zombienet's native provider in WSL. The relay
uses its standard trie, PVF workers and host ABI. Parachain validation code contains
the e-NOMT proof verifier; registration alone is not evidence of successful validation.

Expected binaries in `/mnt/d/CodexBuilds/enomt-parachain/bin`:
`zombienet`, `polkadot`, `polkadot-prepare-worker`, `polkadot-execute-worker`,
`parachain-template-node`, `enomt-para-tx`, and `enomt-para-proof`.

```sh
python3 scripts/enomt-parachain/setup-tools.py
bash scripts/enomt-parachain/build.sh
python3 scripts/enomt-parachain/verify-sandbox.py --out /path/to/sandbox-evidence
python3 scripts/enomt-parachain/verify-cli.py --out /path/to/cli-evidence
bash scripts/enomt-parachain/launch.sh
# In another shell, once Zombienet reports the network running:
python3 scripts/enomt-parachain/verify-network.py --out /path/to/run/evidence
```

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
The genesis-head export creates temporary NOMT state so the registered header and
collator agree; this does not change relay database configuration.

The initial runtime has fixed genesis Aura authorities, one block per Aura slot and
one unincluded candidate. It supports balances and remarks, without session rotation,
Sudo, XCM, dynamic collator selection, child storage, indexed event topics or nonempty
prefix iteration. Incoming DMP/HRMP is rejected. The signed extension omits storage
weight reclamation. This is a deliberately restricted new chain, not a migration of
an existing trie chain. Qualification requires actual relay-backed progression and
negative PVF checks in addition to native storage tests.
