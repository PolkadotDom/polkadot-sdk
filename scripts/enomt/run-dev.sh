#!/usr/bin/env bash
set -euo pipefail
task_target="${CARGO_TARGET_DIR:-/mnt/d/CodexBuilds/enomt-solo/target}"
task_data="${ENOMT_DATA_DIR:-/mnt/d/CodexBuilds/enomt-solo/dev-chain}"
exec "$task_target/debug/solochain-template-node" \
  --dev --database nomt --sync full --state-pruning 32 --blocks-pruning archive \
  --base-path "$task_data" --listen-addr /ip4/127.0.0.1/tcp/30333 \
  --no-telemetry --no-mdns --no-prometheus "$@"
