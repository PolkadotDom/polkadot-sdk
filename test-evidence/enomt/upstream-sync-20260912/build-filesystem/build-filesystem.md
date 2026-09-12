# Build filesystem validation — 2026-09-12

Use a native Linux filesystem for the Cargo target. On this installation, the
WSL D: DrvFS mount retained fractional timestamps from ordinary writes but
truncated explicitly assigned timestamps to whole seconds. Cargo then treated
unchanged build outputs as stale. This is an observed installation-specific
issue, not a claim that every WSL or Windows filesystem behaves this way.

| Check | Native ext4 | D: DrvFS (`9p`) |
| --- | --- | --- |
| Explicit fractional timestamp probe | All 5 samples exact | All 5 truncated |
| Unchanged generated-source Cargo fixture | `Fresh`; no rustc or build-script execution | Recompiled; build script ran again |
| SDK preparation preflight | Exit 0 | Exit 1 before Cargo |

The tiny dependency-free crate uses `build.rs` to generate an included Rust file.
Its source stayed byte-identical on C: throughout both comparisons. The native
second build took 0.055 s and kept the build-script count at 1; the DrvFS second
build took 0.422 s and raised that count to 2. The trace identified an unchanged
dependency timestamp `1789220342.341673800` compared with a truncated output
timestamp `1789220342.000000000`. Each isolated target used less than 1 MiB and
was removed afterward. These fixture checks are separate from full SDK build
and runtime/network validation.

## Normal target selection

From a WSL shell, the build scripts default to a native home-directory cache:

```sh
export CARGO_TARGET_DIR="$HOME/.cache/enomt-sdk/target"
mkdir -p "$CARGO_TARGET_DIR"
python3 scripts/enomt/prepare-wsl.py
```

The home filesystem must have enough free space; preparation verifies actual
timestamp behavior rather than trusting the path name. The parachain build's
`ENOMT_PARA_TARGET_DIR` override takes precedence over `CARGO_TARGET_DIR`, so
unset or align that override when changing targets. Keep the same target across
unchanged builds. This does not change global Cargo configuration.

## Reusing this machine's existing build volume

[Recorded volume metadata](build-volume.json) identifies the existing image
`/mnt/d/CodexBuilds/enomt-upstream-sync-20260912/sdk-build.ext4`, its mount point
`/mnt/enomt-upstream-build`, and target `/mnt/enomt-upstream-build/sdk-target`.
The image contains a reusable ext4 filesystem. **Never format, truncate, replace,
or recreate this existing image to resume a build.** The recorded keeper PID and
start ticks are historical process metadata; do not use them blindly to signal a
process. Keep the working WSL session available while building, and recheck the
mount after a WSL shutdown or restart.

While the volume is mounted and a build is active, only inspect it and reuse its
target; do not remount, unmount, detach its loop device, or move the image:

```sh
findmnt --mountpoint /mnt/enomt-upstream-build
sudo losetup -j /mnt/d/CodexBuilds/enomt-upstream-sync-20260912/sdk-build.ext4
export CARGO_TARGET_DIR=/mnt/enomt-upstream-build/sdk-target
```

Confirm that `findmnt` shows ext4 and its source loop device appears in the
`losetup` output for this exact image. If the mount point is already occupied by
another filesystem, stop and resolve that mismatch instead of mounting over it.

After a restart, only when this image is not mounted or in use, the following
reuses it without formatting. Run from outside the mount point:

```sh
build_image=/mnt/d/CodexBuilds/enomt-upstream-sync-20260912/sdk-build.ext4
build_mount=/mnt/enomt-upstream-build
test -f "$build_image" || { echo 'Existing build image is missing'; exit 1; }
if mountpoint -q "$build_mount"; then
  echo 'Already mounted: inspect findmnt and losetup before reuse; no remount performed.'
else
  # If losetup reports this image elsewhere, inspect that existing mapping first.
  if sudo losetup -j "$build_image" | grep -q .; then
    echo 'Image already has a loop mapping; inspect it before mounting.'
    exit 1
  fi
  sudo mkdir -p "$build_mount"
  sudo mount -t ext4 -o loop,noatime "$build_image" "$build_mount"
fi
findmnt --mountpoint "$build_mount"
sudo losetup -j "$build_image"
```

After confirming the expected image and ext4 mount, select the existing target
and run preparation from the SDK checkout:

```sh
export CARGO_TARGET_DIR=/mnt/enomt-upstream-build/sdk-target
python3 scripts/enomt/prepare-wsl.py
```

For a deliberate clean unmount, first wait for every build and process using
this volume to finish, leave directories beneath it, and inspect users with
`sudo fuser -vm /mnt/enomt-upstream-build`. Then run `sync` followed by
`sudo umount /mnt/enomt-upstream-build`. A normal unmount should refuse a busy
filesystem; do not bypass that protection with forced/lazy unmount or loop-device
detachment. Leave the image intact for reuse.

## Evidence and reproduction

Raw logs, JSON results, and runners below are copied unchanged from the original
workspace evidence. Absolute paths inside raw observations identify this test
machine; documentation links and runner locations are repository-relative.

- [DrvFS and Linux timestamp observations](timestamp-precision-20260912.json)
- [Mounted build-volume timestamp observations](timestamp-precision-build-volume-20260912.json)
- [Both SDK preparation preflight results](build-preflight-validation-20260912.json)
- [Actual Cargo build results and source hashes](cargo-cache-probe-20260912.json)
- [Native first](cargo-cache-probe-20260912-native-1.log) / [native unchanged second](cargo-cache-probe-20260912-native-2.log) fingerprint logs
- [DrvFS first](cargo-cache-probe-20260912-drvfs-1.log) / [DrvFS unchanged second](cargo-cache-probe-20260912-drvfs-2.log) fingerprint logs
- [Timestamp probe runner](probe-timestamp-precision.py) and [Cargo cache probe runner](probe-cargo-cache.py)

From the SDK root, rerun small probes only in directories you own. A fresh output
name is required because the runners refuse to overwrite evidence:

```sh
evidence="$PWD/test-evidence/upstream-sync-2026-09-12/build-filesystem"
python3 -B "$evidence/probe-timestamp-precision.py" --directory "$CARGO_TARGET_DIR"
# Pick a writable native parent distinct from the active SDK target:
probe_parent="$HOME/.cache/enomt-sdk/probes"
mkdir -p "$probe_parent"
python3 -B "$evidence/probe-cargo-cache.py" \
  --native-parent "$probe_parent" \
  --output "$evidence/cargo-cache-repeat.json"
```

The Cargo probe is offline, uses one job and zero debug information, and creates
and removes only its own fresh source/target directories. Its optional
`--drvfs-parent` allows the same bounded comparison on a writable DrvFS directory.
No active mount, process, SDK source, global configuration, or existing build
artifact was changed when packaging this record.
