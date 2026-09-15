# e-NOMT showcase

A portable dashboard and tweet media for the completed e-NOMT parachain
qualification. The historical results are separate from current local RPC
observations. All assets and evidence are local; there are no external analytics,
fonts, scripts or API services.

The media retains its original qualification date. For the combined standalone
and parachain branch, see the [fresh September 15 verification](../test-evidence/consolidation-20260915/README.md).

## Share

- `exports/enomt-showcase.mp4`: silent 1600×900 H.264 video. Four recorded
  qualification sections followed by a real live RPC segment with advancing
  relay-finalized parachain height. This is a browser recording, not simulated
  block production.
- `exports/enomt-showcase.png`: 1600×900 overview image.
- `exports/live-network.png`: the live scene captured during the video.
- `tweet.txt`: suggested post text. No tweet has been posted.
- `commits.json`: implementation branches and commit IDs.

The local URL below is for this computer. For public review, share the media and
the source/evidence bundle. The directory can also be served as static files;
the live panel then reports offline unless the read-only local API is present.

## Open the dashboard

In WSL, from this SDK checkout:

```sh
python3 showcase/serve.py --port 8792
```

Open `http://127.0.0.1:8792`. The server binds loopback only. Its fixed collector
reads the four dev nodes at ports 9945, 9946, 9950 and 9951, compares a common
finalized relay anchor, reads the parachain head committed there and checks both
parachain nodes have that header. It exposes no arbitrary RPC forwarding or
write operation. It neither submits transactions nor manages chain processes.

Use `--static` to inspect only recorded evidence without node binaries. Stop this
showcase server with Ctrl-C in its launching terminal; the chain nodes continue.

## Verify

```sh
python3 -B showcase/verify-evidence.py
python3 -B showcase/test_verify_evidence.py -v
# Also compare the original archived files when the complete workspace is present:
python3 -B showcase/verify-evidence.py --source-root ..
```

The browser independently checks the SHA-256 of every public evidence file
against `evidence.json`. The Python verifier also checks the assertions behind
the results and rejects malformed/tampered bundles. Hashes establish integrity
against the manifest; they do not authenticate a rewritten bundle or replace
independent reproduction. Sanitized evidence explicitly records its derivation
and original source hashes. Paths, process arguments and keys are excluded.

`exports/qa.json` records browser checks, current observations, and the actual
observations displayed during video capture. It is not a continuous monitoring
record. The dashboard clears live values when its API is unavailable or stale.

## Re-render

With a local server running, Node.js, Playwright with Chromium, and Python:

```sh
# Set NODE_PATH to the installed Playwright node_modules directory if needed.
node showcase/capture.cjs
python -m pip install --target showcase/.render-deps imageio-ffmpeg==0.6.0
python showcase/export-video.py
```

The capture checks desktop and five mobile sections, evidence links, denied
source paths and RPC writes, disconnected behavior, and real finalized-height
progress. Raw WebM and render dependencies are ignored by Git. The MP4 is silent
and encoded with H.264/yuv420p, 30 fps and fast-start metadata. Capture requires
the test network to be running and advancing.

## Claim boundaries

This demonstrates a fresh, restricted e-NOMT parachain on a local development
network with stock Polkadot stable2512 relay binaries in Secure Validator Mode.
The runtime has balances/remarks and fixed authorities. It relies on local relay
RPC context. It does not claim mainnet deployment, an independent security audit,
production performance results, XCM or arbitrary runtime compatibility. See
`../ENOMT_PARACHAIN.md` and `evidence/runtime-contract.json` for the full scope.
