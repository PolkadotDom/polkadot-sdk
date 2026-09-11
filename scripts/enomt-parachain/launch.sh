#!/usr/bin/env bash
set -euo pipefail
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
bin_dir="${ENOMT_PARA_BIN_DIR:-/mnt/d/CodexBuilds/enomt-parachain/bin}"
config="$(python3 "$script_dir/generate-network.py" --bin-dir "$bin_dir" "$@")"
run_dir="$(dirname -- "$config")"
export PATH="$bin_dir:$PATH"
exec "$bin_dir/zombienet" -p native -l text -d "$run_dir/network" spawn "$config"