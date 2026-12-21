# Hosting the e-NOMT demo on Polkadot

Use these Linux templates with the [bulk coretime launch plan](../PUBLIC-LAUNCH.md).
They are meant for a short public experiment with **test UNIT only**. Provisioning,
registration, the decision to enable a paid unlock and purchase of a region are separate
operator actions. **Keep authoring off until step 7 of that plan.** A first block can lock
the manager and a second can trigger the optional paid request.

## Infrastructure and trust

| Host | Services | Inbound TCP |
| --- | --- | --- |
| A | Stock Polkadot relay full node and e-NOMT collator with one Aura key | 30334 and 30335 for relay traffic. Restrict 30333 to B where feasible. |
| B | Independent stock relay, e-NOMT follower and bootnode, gateway, faucet, nginx | 30333 for parachain peers, 30334 and 30335 for relay traffic, 80 for ACME and 443 for the two HTTPS sites |

The collator dials B using the public bootnode from genesis. Both parachain nodes verify
blocks in full using `--database nomt`. They trust their respective local stock relay
nodes on `ws://127.0.0.1:9945` for context. Cumulus also runs its own minimal relay P2P
network on 30335. No validator key or validator stake is needed for these hosts.
All RPC and application ports stay on loopback. B has **no Aura key**. The faucet runs
as a separate user on B and controls all its test tokens. Keep real assets, the DOT
manager and any signing device off both servers. These two hosts are still one operator
and one collator. A second authority needs a separate host and a distinct genesis key.

For an initial capacity estimate, budget two dedicated x86-64 Linux hosts with eight fast
cores, 64 GB RAM, expandable 1 TB or larger local NVMe, stable public IPv4 and a reliable
uplink with bandwidth and DDoS protection. These are starting estimates informed by the
[collator](https://developers.polkadot.com/node-infrastructure/run-a-collator/) and
[RPC node](https://developers.polkadot.com/node-infrastructure/run-a-node/parachain-rpc/)
guides. Measure actual memory, I/O, egress and disk growth under rehearsal load. Both hosts
archive parachain block bodies indefinitely and retain only a moving window of state.
Use native ext4 storage. Ensure the node can use its Linux database I/O backend.
Avoid shared network storage. Sync clocks, apply current security patches and monitor
free disk space. Include backups, host costs, egress and domain registration in the budget.

1. Use a maintained Ubuntu release with systemd, Python 3.10+, `jq`, `curl` and `sudo`.
   Use dedicated hosts without other users or sites. Allow SSH only via an administration
   network. Permit outbound DNS, time sync, HTTPS and peer connections. Apply default-deny
   inbound rules at both provider and host for IPv4 **and** IPv6 before starting anything.
   Keep 8787, 8790, 9945, 9946, 9950, 9951 and all metrics ports private. These templates
   select TCP listeners. Keep 443 closed to the public during rehearsal.
2. Replace `example.org` with a domain you control. Create unproxied DNS A records for
   `peer`, `rpc` and `faucet` pointing to B. The templates assume nginx sees each direct
   client IP and listens on IPv4. Omit AAAA records unless adding the matching IPv6 listeners
   and firewall rules. Do not put a general HTTP proxy in front of the P2P name.
3. Use a currently supported [official Polkadot relay binary](https://github.com/paritytech/polkadot-sdk/releases)
   compatible with the live relay, pinned and verified against its release checksums.
   Follow the [relay node instructions](https://developers.polkadot.com/node-infrastructure/run-a-node/relay-chain/full-node/).
   Keep the local test harness's old pinned relay for reproducible local tests only.
   Use the tested e-NOMT release build from the launch plan on both hosts. Verify artifact
   hashes independently before installing. Record the exact relay release, SDK and database
   commits, builds and hashes in the release record.

## Before genesis

Run from this `hosting/` directory on **each** host. Set `BIN` to the absolute directory
of the verified e-NOMT release binaries and `RELAY` to the verified stock `polkadot`
executable. Commands assume a fresh deployment. Review existing services and paths before
reusing a host. Install the units only on the hosts specified.

```sh
set -eu
: "$BIN" "$RELAY"
sudo useradd --system --user-group --home-dir /var/lib/enomt --shell /usr/sbin/nologin enomt
sudo useradd --system --user-group --home-dir /var/lib/enomt-relay \
  --shell /usr/sbin/nologin enomt-relay
sudo install -d -m 0755 /opt/enomt /etc/enomt
sudo install -d -m 0700 -o enomt -g enomt /var/lib/enomt
sudo install -m 0755 "$BIN/parachain-template-node" /usr/local/bin/
sudo install -m 0755 "$RELAY" /usr/local/bin/polkadot
sudo install -m 0644 preflight.py /opt/enomt/
sudo install -m 0644 enomt-relay.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now enomt-relay
sudo journalctl -u enomt-relay --no-pager -n 30
```

Wait for a synced, peered, finalizing relay on each host. Check `python3 -IB
/opt/enomt/preflight.py relay` and compare the latest finalized block with an independent
source. Preflight checks genesis, RPC method availability, peer count, sync and a nonzero
finalized height. Also confirm finality advances over time.

Generate a new P2P identity on **each** machine, exactly once. Back up the private files
securely. The command refuses to replace an existing identity.

```sh
sudo -u enomt sh -ec '
  umask 077
  cd /var/lib/enomt
  test ! -e peer
  /usr/local/bin/parachain-template-node key generate-node-key --file peer
'
sudo -u enomt /usr/local/bin/parachain-template-node key inspect-node-key \
  --file /var/lib/enomt/peer
```

Use only **B's** printed public peer ID for `PARA_BOOT_MULTIADDR` in the launch plan.
The explicit TCP listener matches `/dns4/peer.example.org/tcp/30333/p2p/PEER_ID`.
The CLI's default transport may differ.

For **A**, create a fresh independent sr25519 Aura key on an offline operator machine.
Use a trusted private terminal with no recording or screen sharing. The following command
prints secret material. Securely back up the phrase and retain only the public address
and 32-byte public key in the launch record. The runtime uses fixed Aura authorities.
The ordinary session-rotation flow for system parachains does not apply here.

```sh
parachain-template-node key generate --scheme Sr25519 --network substrate --words 24
```

For **B**, provision the faucet and gateway. The faucet seed is created in a private
directory without printing the seed. The last line prints only `FAUCET_SS58`. Store an
encrypted offline backup and never use the same key on any other chain.

```sh
sudo useradd --system --user-group --home-dir /var/lib/enomt-faucet \
  --shell /usr/sbin/nologin enomt-faucet
sudo useradd --system --user-group --no-create-home --shell /usr/sbin/nologin enomt-gateway
sudo install -d -m 0700 -o enomt-faucet -g enomt-faucet /var/lib/enomt-faucet
sudo install -d -m 0755 /opt/enomt/faucet
sudo install -m 0644 ../faucet/faucet.py ../faucet/index.html ../faucet/style.css \
  ../faucet/app.js /opt/enomt/faucet/
sudo install -m 0644 gateway.py /opt/enomt/
sudo install -m 0755 "$BIN/enomt-para-tx" /usr/local/bin/
sudo -u enomt-faucet sh -ec '
  umask 077
  cd /var/lib/enomt-faucet
  python3 -c "import secrets; open(\"seed\",\"x\").write(\"0x\"+secrets.token_hex(32))"
  /usr/local/bin/enomt-para-tx faucet-account < seed
'
```

Return to steps 3–4 of the [launch plan](../PUBLIC-LAUNCH.md). Confirm the exact para ID,
manager, unlock option, bootnode, Aura and faucet identities before signing anything.

## Install the pinned registration bundle

Set `OUT` on **each** host to the trusted directory produced by `public-genesis.py`.
Verify its manifest through a source independent of the RPC. Confirm that
`nodeSha256` matches the installed release and that `genesisHash`, `validationCodeHash`
and the complete raw spec match the approved registration. Never substitute a development spec.

```sh
sudo install -m 0644 "$OUT/raw.json" "$OUT/manifest.json" /etc/enomt/
jq '{chainId,paraId,genesisHash,validationCodeHash,auraPublicKeys,faucet,
     managerUnlockEnabled}' /etc/enomt/manifest.json
```

On **A only**, insert the Aura phrase privately when prompted. Never send a seed to
an RPC, put it in an argument or use a development key. Protect the keystore like the
original phrase. Check the public key against `auraPublicKeys`. Do **not** start the
collator yet.

```sh
sudo -u enomt sh -ec '
  umask 077
  /usr/local/bin/parachain-template-node key insert --key-type aura \
    --scheme Sr25519 --chain /etc/enomt/raw.json --base-path /var/lib/enomt
'
sudo -u enomt python3 -IB /opt/enomt/preflight.py collator
sudo install -m 0644 enomt-collator.service /etc/systemd/system/
sudo systemctl daemon-reload
```

On **B only**, verify that the faucet signer address matches the manifest. The
registration bundle, service files, gateway code and domain configuration are root-owned.
Replace the domain in both the origin and nginx templates.

```sh
DOMAIN=example.org
FAUCET_SS58=$(sudo -u enomt-faucet sh -ec \
  '/usr/local/bin/enomt-para-tx faucet-account < /var/lib/enomt-faucet/seed')
test "$FAUCET_SS58" = "$(jq -er .faucet /etc/enomt/manifest.json)"
GENESIS_HASH=$(jq -er .genesisHash /etc/enomt/manifest.json)
printf 'GENESIS_HASH=%s\nFAUCET_ORIGIN=https://faucet.%s\n' "$GENESIS_HASH" "$DOMAIN" \
  | sudo tee /etc/enomt/public.env >/dev/null
sudo -u enomt python3 -IB /opt/enomt/preflight.py follower
sudo install -m 0644 enomt-follower.service enomt-gateway.service enomt-faucet.service \
  /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemd-analyze verify /etc/systemd/system/enomt-*.service
sudo systemctl enable --now enomt-follower
```

The startup check also rejects the wrong relay genesis, a raw spec or executable digest
mismatch, and an incorrect peer or Aura keystore for the designated role. It checks the
keystore filename, not proof of possession. Verify signing independently. This follower
unit assumes B is the designated bootstrap peer. A third-party follower should run
the same `ExecStart` with its **own** peer identity, base path and independent relay,
without the operator's bootstrap-only preflight or any authoring key.

## TLS on B

Use a dedicated, maintained nginx installation and Certbot. This example assumes
`/etc/nginx/conf.d/*.conf` is included from the `http` context. Disable any public default
site or unrelated listeners. First serve the [ACME challenge](acme.conf) on port 80.
Check DNS and replace the example domain. The [webroot method](https://eff-certbot.readthedocs.io/en/stable/using.html#webroot)
leaves the challenge location available for renewals.

```sh
test "$DOMAIN" != example.org
sudo install -d -m 0755 /var/www/enomt-acme
sed "s/example[.]org/$DOMAIN/g" acme.conf | sudo tee /etc/nginx/conf.d/enomt-acme.conf >/dev/null
sudo nginx -t
sudo systemctl enable --now nginx
sudo systemctl reload nginx
sudo certbot certonly --webroot -w /var/www/enomt-acme --cert-name enomt-demo \
  -d "rpc.$DOMAIN" -d "faucet.$DOMAIN"
sed "s/example[.]org/$DOMAIN/g" nginx.conf | sudo tee /etc/nginx/conf.d/enomt.conf >/dev/null
sudo nginx -t
sudo systemctl reload nginx
printf '#!/bin/sh\nnginx -t && systemctl reload nginx\n' \
  | sudo tee /etc/letsencrypt/renewal-hooks/deploy/enomt >/dev/null
sudo chmod 0755 /etc/letsencrypt/renewal-hooks/deploy/enomt
sudo certbot renew --dry-run --cert-name enomt-demo
```

Check that the Certbot renewal timer is enabled. Keep the certificate key root-only.
The [proxy template](nginx.conf) terminates [TLS](https://nginx.org/en/docs/http/configuring_https_servers.html),
[replaces request headers](https://nginx.org/en/docs/http/ngx_http_proxy_module.html)
and enforces [per-IP and host limits](https://nginx.org/en/docs/http/ngx_http_limit_req_module.html).
Do not point nginx at either raw node. The gateway and faucet are private loopback apps
which trust their local proxy. Protect system access and set retention for nginx error logs,
which can include client IPs.

## Start and check

After the registration, coretime and unlock checks in the [launch plan](../PUBLIC-LAUNCH.md)
pass, start **A** at the agreed authoring time.

```sh
sudo systemd-analyze verify /etc/systemd/system/enomt-*.service
sudo systemctl enable --now enomt-collator
sudo journalctl -u enomt-collator -f
```

Verify that peer counts rise, Aura authors blocks and independent Polkadot relay finality
includes those parachain heads. Follow the launch plan's **confirmed** unlock check and
private proof verification before enabling the public services. On **B**, start gateway
and faucet with the external firewall still restricting HTTPS to operators.

```sh
sudo systemctl enable --now enomt-gateway enomt-faucet
sudo ss -lntp
RPC="https://rpc.$DOMAIN"
curl -fsS "$RPC" -H 'Content-Type: application/json' \
  -d '{"id":1,"jsonrpc":"2.0","method":"chain_getBlockHash","params":[0]}' \
  | jq -e --arg genesis "$GENESIS_HASH" '.result == $genesis'
curl -fsS "https://faucet.$DOMAIN/config" \
  | jq -e --arg genesis "$GENESIS_HASH" --arg sender "$FAUCET_SS58" \
    '.genesis == $genesis and .sender == $sender'
curl -sS -o /dev/null -w '%{http_code}\n' "$RPC" -H 'Content-Type: application/json' \
  -d '{"id":1,"jsonrpc":"2.0","method":"rpc_methods","params":[]}'
```

The last command should return **400**. From an independent machine check certificate
validation, the [public proof path](../verify-public.py), and a [funded transfer](../faucet/README.md#try-a-transfer)
through finality. Confirm that only intended ports are reachable and the test machine sees
the same genesis as the signed release record. Open port 443 to the community after these
checks. Monitor finalized-height lag, candidate rejections, peer counts, disk growth,
certificate expiry, proxy errors, remaining coretime and faucet balance. Stop payouts with
`sudo systemctl disable --now enomt-faucet`. Stop RPC independently with
`sudo systemctl disable --now enomt-gateway`. Preserve the claims database and keys. Use
the release's exit plan before stopping the collator or allowing capacity to expire.

## Public RPC contract

Use JSON-RPC 2.0 with a single request ID, `Content-Type: application/json` and positional
parameters over HTTPS POST `/`. The proxy accepts up to 4 KiB and permits browser clients
without credentials. Requests are limited to five per second per IP and 25 per second per
host with small bursts. Four calls can reach the follower concurrently. The gateway limits
submissions to five per IPv4 or IPv6
/64 and sixty total per rolling minute in memory. Restarting the gateway resets that quota.
The [faucet](../faucet/README.md) has separate persistent quotas. A successful submission
means pool acceptance. Check the finalized block and balances yourself.

| Method | Accepted parameters |
| --- | --- |
| `system_chain`, `system_chainType`, `system_name`, `system_version`, `system_health`, `system_properties`, `chain_getFinalizedHead` | Empty |
| `chain_getBlockHash` | Optional single nonnegative integer height |
| `chain_getHeader`, `chain_getBlock`, `state_getRuntimeVersion`, `state_getMetadata` | Optional 32-byte block hash |
| `state_getStorage` | One hex key of 1–128 bytes and optional block hash |
| `state_getReadProof` | List of 1–4 distinct hex keys of 1–128 bytes and optional block hash |
| `system_accountNextIndex` | SS58 account formatted with prefix 42 |
| `payment_queryInfo` | Signed v4 extrinsic and optional block hash |
| `author_submitExtrinsic` | One signed v4 extrinsic of 100–1024 bytes including SCALE length |

The [gateway](gateway.py) checks framing. The node authenticates signatures and enforces
runtime call filters. Arbitrary runtime calls, key management, batching, subscriptions and
WebSocket upgrades are excluded. A private full follower is appropriate for wallets that
need other methods. The scoped HTTPS API suffices for the supplied verifier and transfer tool.

## Rehearsal checks

```sh
python3 -B test_hosting.py -v
python3 -B test_nginx.py -v
```

The first suite uses mock responses and temporary files. The second needs nginx on
`PATH` and tests header replacement, routing and body limits on ephemeral loopback ports.
It removes TLS from the test copy only. Test real TLS, firewall rules, node compatibility,
capacity, failure recovery and registration with the actual deployment separately.
