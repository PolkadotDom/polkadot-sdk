#!/usr/bin/env bash
# Build from the isolated parachain checkout; retain the tested solo binaries.
set -euo pipefail
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
sdk_dir="$(cd -- "$script_dir/../.." && pwd)"
bin_dir="${ENOMT_PARA_BIN_DIR:-$HOME/.cache/enomt-parachain/bin}"
cd "$sdk_dir"
export CARGO_TARGET_DIR="${ENOMT_PARA_TARGET_DIR:-${CARGO_TARGET_DIR:-$HOME/.cache/enomt-sdk/target}}"
export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-4}"
export CARGO_PROFILE_DEV_DEBUG=0
export CARGO_INCREMENTAL=0
export WASM_BUILD_WORKSPACE_HINT="$sdk_dir"
unset SKIP_WASM_BUILD
python3 scripts/enomt/prepare-wsl.py
cargo build --locked -p parachain-template-node -p enomt-pvf-check -p enomt-proof-tools
mkdir -p "$bin_dir"
for executable in parachain-template-node enomt-para-tx enomt-pvf-check enomt-para-proof enomt-relay-proof; do
    # Refuse to overwrite an executable currently in use (Linux ETXTBSY).
    cp "$CARGO_TARGET_DIR/debug/$executable" "$bin_dir/$executable"
done
printf 'Built parachain binaries in %s\n' "$bin_dir"
