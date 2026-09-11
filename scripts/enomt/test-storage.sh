#!/usr/bin/env bash
set -euo pipefail
task_root="$(cd "$(dirname "$0")/../.." && pwd)"
task_build_root="${ENOMT_BUILD_ROOT:-/mnt/d/CodexBuilds/enomt-solo}"
export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-4}"
export CARGO_PROFILE_DEV_DEBUG=0
export CARGO_INCREMENTAL=0
export WASM_BUILD_WORKSPACE_HINT="$task_root"
cd "$task_root"
python3 scripts/enomt/prepare-wsl.py
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$task_build_root/target}"
SKIP_WASM_BUILD=1 cargo test -p sp-state-machine --lib state_backend::tests::
SKIP_WASM_BUILD=1 cargo test -p sc-state-db
SKIP_WASM_BUILD=1 cargo test -p sc-client-db -- \
  nomt_recovery children_write_read_remove delete_only_when_negative_rc
cd "$task_root/../enomt-solo-db"
export CARGO_TARGET_DIR="$task_build_root/core-target"
cargo test -p nomt-core
cargo check -p nomt-core --no-default-features --features blake3-hasher,codec,serde
cargo test -p nomt --lib --test iterator --test overlay --test wal --test rollback \
  --test prev_root_check --test add_remove --test collision_leaf \
  --test prove_in_session --test witness_check --test multi_key_witness -- --test-threads=2
