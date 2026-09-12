#!/usr/bin/env bash
set -euo pipefail
task_root="$(cd "$(dirname "$0")/../.." && pwd)"
task_build_root="${ENOMT_BUILD_ROOT:-$HOME/.cache/enomt-sdk}"
export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-4}"
export CARGO_PROFILE_DEV_DEBUG=0
export CARGO_INCREMENTAL=0
export WASM_BUILD_WORKSPACE_HINT="$task_root"
cd "$task_root"
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$task_build_root/target}"
python3 scripts/enomt/prepare-wsl.py
SKIP_WASM_BUILD=1 cargo test --locked -p sp-state-machine --lib state_backend::tests::
SKIP_WASM_BUILD=1 cargo test --locked -p sc-state-db
SKIP_WASM_BUILD=1 cargo test --locked -p sc-client-db -- \
  nomt_recovery children_write_read_remove delete_only_when_negative_rc
cd "$task_root/../enomt-solo-db"
# NOMT beatree unit tests create anonymous files unsupported by this WSL DrvFS
# mount. Only these native commands receive TMPDIR; caller/SDK settings stay intact.
(
  task_native_tmp="$(mktemp -d /tmp/enomt-native-tests.XXXXXXXX)"
  if [[ "$(stat -f -c %T "$task_native_tmp")" != "ext2/ext3" ]]; then
    printf 'This WSL qualification harness expects ext4 temporary storage under /tmp\n' >&2
    rmdir -- "$task_native_tmp"
    exit 1
  fi
  # mktemp above created this exact directory under /tmp for this invocation.
  trap 'rm -rf -- "$task_native_tmp"' EXIT
  export CARGO_TARGET_DIR="$task_build_root/core-target"
  TMPDIR="$task_native_tmp" cargo test --locked -p nomt-core
  TMPDIR="$task_native_tmp" cargo check --locked -p nomt-core --no-default-features --features blake3-hasher,codec,serde
  TMPDIR="$task_native_tmp" cargo test --locked -p nomt --lib --test iterator --test overlay --test wal --test rollback \
    --test prev_root_check --test add_remove --test collision_leaf \
    --test prove_in_session --test witness_check --test multi_key_witness -- --test-threads=2
)
