# Focused native tests: 86 passed

The root `result.json` and nine logs are exact copies of `para-focused-tests-unified-01`. The seven completed groups total **86 passed, 0 failed, 0 ignored**: state backend 13, state DB 48, client DB 6, PVF backend 13, relay RPC 1, relay proof merge 2, and PVF helper 3. `provenance.json` records each source archive path, byte length, and SHA-256; original absolute paths inside the evidence are retained.

The runner compiled the seven named packages together using `cargo test --locked --no-run --lib --bins --message-format=json-render-diagnostics`. It selected test executables from Cargo compiler-artifact records using package/manifest, target name, and kind, then invoked those exact executables with the filters recorded in `result.json`. The result records the seven selected artifacts and their SHA-256 values. `compile.log` preserves the Cargo artifact output; no binaries are included in this archive.

Every step used `SKIP_WASM_BUILD=1`. These are native focused tests, including helper mutation unit tests; they do not demonstrate a fresh runtime Wasm build or 11 real-candidate PVF rejections. The final full build must run with that variable unset. Live relay inclusion, finality, transfers, and restart qualification are separate and are not claimed here.

The result records pre-merge HEAD only and explicitly does not identify all working-tree changes. Use the later final build provenance for exact merged source identity; do not treat the old HEAD field as the tested source commit.

`interrupted-01/` preserves the earlier attempt in full (result plus six logs, approximately 165 KB). Its result is `passed: false`, with `KeyboardInterrupt`, after four groups reported 80 passes and no failures. The relay RPC step has no exit code or test result. That attempt is incomplete and is not added to the 86 unique tests above. All log hashes, including the interrupted log, match their original result records.

To verify the archived bytes from this directory on Linux/WSL:

```sh
sha256sum --check SHA256SUMS
```

The checksum list covers all files in this directory and its interrupted-attempt subdirectory except itself. `.gitattributes` disables line-ending conversion to preserve hashes. Checksums detect changes to this archive; they do not independently establish test execution or constitute an external attestation.
