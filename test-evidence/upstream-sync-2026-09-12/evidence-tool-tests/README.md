# Evidence tooling fixtures

These are exact-byte copies of the 2026-09-12 offline fixture results from
`research/enomt/evidence-binding-fixtures-20260912.{json,log}` in the parent
workspace. `SHA256SUMS` hashes the retained files; local Git attributes preserve
their bytes. No live RPC, node process, or Cargo build was involved.

Run from this SDK checkout:

```sh
python3 -B scripts/enomt-parachain/test-evidence-binding.py
```

All eight tests passed. They cover exact input copies, changed historical
validation code, changed runtime-API code, forged PVD size, insufficient
authenticated size, a mismatched PoV header, stock worker options, and forbidden
worker overrides. Syntax checks and both verifier help commands also passed.
These tests exercise qualification tooling; actual candidate validity requires
the separately recorded production PVF replay and live network qualification.

Verify retained bytes from this directory with `sha256sum -c SHA256SUMS`.
