# Successful full build and fresh preflight

`para-build-final-01.log` records the successful full build (`Finished dev profile ... in 2m 09s`) and installation of four binaries. The build used `scripts/enomt-parachain/build.sh`, which explicitly unsets `SKIP_WASM_BUILD`; the parachain runtime build with Wasm enabled passed. This is separate from earlier focused native tests with `SKIP_WASM_BUILD=1`. The build task exited 0. The installed binaries are `parachain-template-node`, `enomt-para-tx`, `enomt-pvf-check`, and `enomt-para-proof`.

`installed-binaries.json` is a labeled projection from the original pre-network build manifest, retaining its source SHA-256, creation time, lockfile hash, repository identifiers, and all installed binary hashes. All eight installed binaries/tools were rehashed during packaging and matched. The large full source manifest is not copied here; final network evidence supplies it separately. Recorded HEAD predates the pending merge; the index tree and merge parent matter for source identity.

The exact fresh CLI result reports **4 passing rejection checks**, each with exit code 1 and the expected guard: alternate database, warp sync, archive state, and pruned block bodies. Four individual guard logs and the CLI runner log are included. Generated chain specifications are omitted; they are not test results.

The exact current-boot sandbox result reports **4 passing worker capability probes** (exit 0): Landlock, seccomp, user namespace/change-root, and secure clone. Host capability does not establish that a running relay enabled secure mode; startup/process evidence is separate.

`tools-manifest.json` pins stock relay and workers to official `polkadot-stable2512`, plus Zombienet v1.3.138, retaining original download URLs and hashes. Polkadot SHA-256: `2bb4d5c8af2375c1713808cf9b11b4d52df6d0a30ff96733a7226578a459fe50`. Individual worker hashes are in both the tools manifest and binary projection. No relay modifications are implied.

These files make no claim of live inclusion, finality, transfers, real-candidate PVF mutation checks, or restart success. Those require separate qualification evidence.

Original logs/results are copied byte-for-byte with absolute paths preserved. `provenance.json` lists each original artifact; `.gitattributes` prevents line-ending conversion. From this directory on Linux/WSL, verify every file except the checksum list itself:

```sh
sha256sum --check SHA256SUMS
```

Checksums verify archive integrity; they are not an external attestation.
