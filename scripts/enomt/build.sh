#!/usr/bin/env bash
set -euo pipefail
task_root="$(cd "$(dirname "$0")/../.." && pwd)"
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$HOME/.cache/enomt-sdk/target}"
export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-4}"
export CARGO_PROFILE_DEV_DEBUG=0
export CARGO_INCREMENTAL=0
export WASM_BUILD_WORKSPACE_HINT="$task_root"
unset SKIP_WASM_BUILD
cd "$task_root"
python3 scripts/enomt/prepare-wsl.py
cargo build --locked -p solochain-template-node
