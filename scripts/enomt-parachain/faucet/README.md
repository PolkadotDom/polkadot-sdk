# e-NOMT test token faucet

A visitor enters a public SS58 address with prefix 42. The service submits one
`Balances.transfer_keep_alive` for **1 UNIT** (10¹² base units) and returns the
transaction hash and recipient's `System.Account` storage key. Tokens are for
testing only. The site never asks visitors for a seed, signature or wallet connection.

**An HTTP 202 means the transaction entered the pool.** Wait for finality, then
check your balance. The [public verifier](../verify-public.py) checks a funded account
against the parachain head and validation code committed by the relay. Use the
operator's published network pins and, ideally, an independently trusted finalized
relay header. Follow the [launch guide](../PUBLIC-LAUNCH.md) for exact commands.
Once funded, try a small transfer to a second test account or a system remark.

After a successful browser claim, save the transaction hash and copy the
verification command from the receipt. It inserts only the public recipient address.
Set the other variables per the
[verification guide](../PUBLIC-LAUNCH.md#how-to-verify-the-demo).
Use the block that includes the claim as `MIN_HEIGHT` and choose a trusted relay
anchor at or after its inclusion. Verify the 1 UNIT balance before spending.

## Try a transfer

Use the operator's published SDK revision on Linux or Ubuntu WSL, Python 3.10+ and
the matching `enomt-para-tx` and `enomt-para-proof` tools. Build them with
`bash scripts/enomt-parachain/build.sh` after the
[SDK setup](../../../ENOMT_INTEGRATION.md). Run from the SDK root. Set
`GENESIS_HASH` to the parachain's published 32-byte block zero hash, `FAUCET_URL`
to its HTTPS faucet origin and `PARA_RPC` to its HTTPS parachain RPC endpoint.

```sh
DEMO=scripts/enomt-parachain/faucet/community.py
WALLET="$HOME/my-enomt-trial"
python3 -B "$DEMO" new --wallet "$WALLET" --genesis "$GENESIS_HASH"
python3 -B "$DEMO" claim --wallet "$WALLET" --faucet "$FAUCET_URL"
python3 -B "$DEMO" transfer --wallet "$WALLET" --rpc "$PARA_RPC"
```

Add `--bin-dir /path/to/tools` to each command for a custom binary directory.
The default is `$HOME/.cache/enomt-parachain/bin`.

1. `new` creates a fresh, private Linux directory containing two random sr25519
   test keys and the pinned genesis hash. It prints the public addresses. Keep
   the directory private. Never import an existing wallet or send real funds.
2. `claim` requests 1 UNIT for the first address, named `account`. Alternatively,
   submit that public address in the browser. Use only one claim method.
3. `transfer` waits for the funded account to finalize, verifies both initial
   e-NOMT proofs, signs a fixed transfer of 0.1 UNIT locally, queries the estimated
   fee and submits through the RPC gateway. It checks the transaction in a block
   reported finalized by the follower and verifies both resulting account proofs.
   It expects one fresh trial with no other transfers to either address.

The transfer receipt reports the **recipient** as `account`, with
`freeBaseUnits` equal to 100000000000. `feeBaseUnits` is the amount deducted
from the sender beyond the 0.1 UNIT. The fee estimate may differ. Use this
recipient and the receipt's `height` as the minimum height for the
[relay-backed check](../PUBLIC-LAUNCH.md#how-to-verify-the-demo). The trial itself
trusts the follower's reported finality. If submission times out, check account
state before attempting another transaction. The disposable keys stay on your
machine and may be discarded after the trial.

## Local trial

Run from the SDK root under Linux with Python 3.10+ and the
[local network](../README.md) running. Wait for finalized parachain blocks.
The faucet uses the matching `enomt-para-tx` binary built by `build.sh`.

```sh
BIN="$HOME/.cache/enomt-parachain/bin"
FAUCET=scripts/enomt-parachain/faucet
python3 -B -m unittest discover -s "$FAUCET" -v
python3 -B "$FAUCET/smoke.py" --signer "$BIN/enomt-para-tx" --community
```

The unit tests use a loopback server with simulated RPC and signer replies. The smoke
test starts an ephemeral HTTP server, pays a fresh disposable recipient from local
Alice, checks duplicate rejection, finds the transaction in a finalized block, compares
the exact balance on the follower and collator, and verifies an e-NOMT witness locally.
`--community` adds the second transfer and fee checks above. Local RPC ports default
to 9951 and 9950. The network qualification runner already includes this test through
the HTTP gateway. Avoid concurrent runs because they advance Alice's nonce.
For the browser receipt and command generation tests, run
`node --test scripts/enomt-parachain/faucet/test_web.js` with Node.js 20 or later.
These tests use simulated browser APIs and send no requests.

For the interactive **local-only** demo, read the local genesis and start the service.

```sh
GENESIS=$(curl -fsS http://127.0.0.1:9951 -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"chain_getBlockHash","params":[0]}' \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["result"])')
python3 -B "$FAUCET/faucet.py" --genesis "$GENESIS" --local-alice \
  --db "$HOME/.cache/enomt-parachain/local-claims.sqlite3" --signer "$BIN/enomt-para-tx"
```

Open <http://127.0.0.1:8787/>. Never proxy this development mode to the internet.
It requires a Local or Development chain and rejects a public origin.

## Public testnet setup

1. Follow the [hosting guide](../hosting/README.md) to provision the unprivileged
   Linux account `enomt-faucet` and its private directory outside any web root.
   Run the following once as this account **before genesis**. The command refuses
   to overwrite an existing seed and prints only the public account.

   ```sh
   umask 077
   cd /var/lib/enomt-faucet
   python3 -c 'import secrets; open("seed","x").write("0x"+secrets.token_hex(32)+"\n")'
   /usr/local/bin/enomt-para-tx faucet-account < seed
   ```

   Use the printed SS58 address as `--faucet` in [public-genesis.py](../public-genesis.py).
   Keep an encrypted backup. The signer expects a dedicated random sr25519 seed
   in a regular owner-only file (mode 0400 or 0600) on Linux. The seed reaches the
   signer via stdin. Never reuse a relay, collator, hardware wallet or real asset key.
   Anyone with access to this host or seed could spend the entire demo allocation.

2. Review the registration manifest from a trusted source. Match the supplied faucet
   address, relay chain, para ID, genesis hash and validation code hash. Run a fully
   synced follower with private loopback RPC, then configure a supervised service
   using the **pinned** parachain `genesisHash` from the manifest. Replace the
   sample origin with the actual HTTPS origin, without a trailing slash.

   ```sh
   python3 -B /opt/enomt/faucet/faucet.py \
     --public-origin https://faucet.example.org --genesis "$GENESIS_HASH" \
     --seed-file /var/lib/enomt-faucet/seed --db /var/lib/enomt-faucet/claims.sqlite3 \
     --signer /usr/local/bin/enomt-para-tx --rpc-port 9951 --daily-limit 100
   ```

   The public mode checks for a Live chain spec. The service checks genesis and
   runtime version against the configured hash and compiled signer before signing.
   Use one writer per seed. Keep the persistent database across restarts. Configure
   a restart policy and monitor finalized height, the sender's balance and rejections.
   Stop the service to pause payouts.

3. Terminate TLS and enforce request and connection limits at a trusted reverse
   proxy on a dedicated hostname. Route only this site to `127.0.0.1:8787`.
   Overwrite `Host` with the public hostname and `X-Real-IP` with the verified
   single client IP, discard untrusted forwarding headers, and preserve `Origin`.
   The public routes are GET `/`, `/style.css`, `/app.js`, `/config` and
   POST `/claim` with JSON `{"address":"<SS58 account>"}` up to 512 bytes.
   Require the same HTTPS origin for claims. Keep the underlying node RPC,
   collator, claim database and signer private. See the [proxy example](../hosting/README.md).

4. Use a fresh address you control for the first browser claim. Save the transaction
   hash, confirm a second request returns 429 and independently verify the balance
   with [verify-public.py](../verify-public.py). Check logs for unexpected failures
   before sharing the URL.

## Limits and trust

Transfers expire after 64 blocks from the signing checkpoint. Requests pause if the
follower reports syncing, finalized height is missing or stale relative to best height,
another faucet nonce is pending, or the latest free balance is below 2 UNIT.
Each account and IPv4 address or IPv6 /64 can request once per rolling 24 hours.
The global minimum interval is 15 seconds. The default rolling budget is 100 requests
(100 UNIT plus fees). A quota reservation persists even if submission times out, since
the transaction may have landed. Inspect `claims` for submission hashes before
intervening. Old records are deleted on subsequent successful reservations. Client
networks are stored as keyed digests with the key in the same database.

Origin checks and per-network limits cannot prevent coordinated abuse. Add proxy
rate limits and, if needed, a challenge at the edge. Quotas limit the application,
while the hot key itself controls the whole endowed balance. The demonstration
service relies on a trusted local RPC and a protected host. Keep it isolated from
systems handling assets of value.
