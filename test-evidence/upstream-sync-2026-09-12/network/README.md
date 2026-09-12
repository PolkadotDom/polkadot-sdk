# Frozen upstream-sync network qualification

This archive records the now-stopped `para-network-01` qualification. Files are exact original bytes, including original source paths. `provenance.json` records source paths and SHA-256 values. Generated launch logs, node YAML, `zombie.json`, raw process arguments, and private keys are excluded. Hashes of selected omitted descriptors are retained without their contents. Selected content was scanned against the generated private node-key values before copying.

`network-result.json` reports **14 passing live checks**, including relay-finalized inclusion, independently matching collator/follower state, a signed transfer, rejection of replay/spent-nonce/forged-signature submissions, and authenticated NOMT membership/absence with negative proof cases. The transfer is at parachain block 6 and relay-finalized block 31; exact hashes are in that result and matching header/proof files.

Both parachain processes were restarted twice. The clean restart finalized height **30**, meeting strict minimum **30**; the forced-kill restart finalized height **35**, meeting strict minimum **35**. Each minimum is one beyond the highest observed pre-restart best header, so recovering previously authored blocks alone cannot satisfy it. Account snapshots are unchanged. Original result files and replacement-node logs are in `restart-clean/` and `restart-kill/`.

`process-before.json` and `process-after.json` each report **4 live nodes and 2 secure relay validators** at their snapshot time. These are historical snapshots, not current liveness: `stop-result.json` records the successful shutdown. Original relay logs are included. During packaging, the exact startup-log byte prefixes, SHA-256 values, and secure-mode marker lines recorded in both snapshots were verified against those frozen logs. Worker capability probes are in the separate build-and-preflight archive.

`pvf-inputs-verified/` contains the strengthened binding result and exact registered Wasm/exported PoV. It binds candidate ancestry and code to matching local finalized relay RPC; exact full PVD and validation-code hash match both relay runtime APIs under the explicit Included assumption at the candidate relay parent. The encoded PoV fits its authenticated size limit. Wasm and PoV hashes match the initial helper inputs. The initial weaker binding result is superseded and omitted. This is local RPC evidence, not an independent relay finality proof.

`pvf-replay.json` and its runner log record the completed offline PVF engine run: **3 positive checks and 11 expected Wasm unreachable rejections**, including missing Aura seal, corrupt Aura signature, and duplicate Aura seal. The valid exported candidate, its returned head, and canonical reconstruction pass. Every negative reports the expected execution trap, rather than an infrastructure failure. Candidate hash, registered-code Blake2 hash, and exported-PoV Blake2 hash match the strengthened binding and archived bytes. The helper result names the initial input path; those bytes are identical to the stronger verified copy archived here.

`build-before.json` and `build-after.json` preserve the full original source/binary manifests captured around qualification. All 8 binary hashes and the Cargo lock hash are unchanged. `provenance-comparison.json` lists all 48 changed SDK paths and verifies they are confined to scripts, test evidence, or Markdown; the native DB has 0 changed paths. No implementation-source changes occurred between these captures. Later documentation and evidence additions are outside this comparison. HEAD predates the pending merge; consult the index trees, merge parents, and changed-file hashes. `archive-checks.json` and the comparison are labeled derived packaging checks, not extra execution results.

From this directory on Linux/WSL, verify every archived file except the checksum list itself:

```sh
sha256sum --check SHA256SUMS
```

`.gitattributes` prevents line-ending conversion. Checksums detect archive changes; they are not an external attestation.
